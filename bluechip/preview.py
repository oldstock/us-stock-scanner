"""Render a private, self-contained snapshot using the bot's plain-text formatters."""

import argparse
import json
from pathlib import Path

from .feed import read
from .report import detail, summary

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>BlueChip | Telegram preview</title>
<style>
*{box-sizing:border-box}body{background:#edf3f7;color:#142d43;margin:0;font:16px/1.5 system-ui,sans-serif}
header{background:#0e2842;color:white}header div,main{max-width:1030px;margin:auto;padding:22px 28px}
header div{display:flex;align-items:center;justify-content:space-between;gap:14px}b{font-size:21px}
header small{color:#b6e4f7;font-weight:600}main{display:grid;grid-template-columns:310px minmax(0,1fr);gap:40px;align-items:start;padding-top:36px}
aside{position:sticky;top:25px}h1{font-size:30px;line-height:1.13;letter-spacing:-1px;margin:0 0 16px}
p,footer{font-size:14px;color:#465e73}form{display:flex;gap:6px;margin:18px 0 10px}
input,button{font:inherit;border:1px solid #b7cddd;border-radius:9px;padding:10px;background:white;color:#163a55}
input{width:100%;min-width:0}button{font-weight:600;cursor:pointer;font-size:14px}
form button,button:hover,button.active{background:#08669d;color:white;border-color:#08669d}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:22px}
nav button{padding:6px 10px}article{background:white;border-radius:16px;box-shadow:0 5px 24px #14365410;overflow:hidden}
article div{background:#d2eaf6;color:#074c73;padding:12px 23px;font-weight:600;font-size:14px}
pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.62 system-ui,sans-serif;font-variant-numeric:tabular-nums;padding:20px 23px}
footer{border-top:1px solid #c7d7e2;padding-top:16px}#date{color:#096294;font-size:13px;text-transform:uppercase;letter-spacing:1px;font-weight:700}
@media(max-width:740px){main{display:block;padding:20px 14px}aside{position:static}footer{font-size:12px;margin-bottom:18px;padding-top:9px}
nav{margin-bottom:12px}header div{padding:13px 16px}pre{font-size:14px;padding:15px}h1{font-size:25px}}
</style></head>
<body><header><div><b>BlueChip</b><small>Telegram preview · Offline</small></div></header>
<main><aside><p id="date"></p><h1>Explore the closing scan</h1>
<p id="count"></p><p>Enter a ticker or try <strong>/scan AMZN</strong>. Use <strong>/scan</strong> for the daily shortlist.</p>
<form><input id="ask" aria-label="Ticker or scan command" placeholder="/scan AMZN" autocomplete="off" list="tickers"><datalist id="tickers"></datalist>
<button>View</button></form><nav aria-label="Quick reports"></nav>
<footer>Historical test only. The prices and estimates are frozen. No orders or Telegram messages are sent. Check the company’s latest disclosures before making decisions.</footer>
</aside><article><div id="cmd"></div><pre id="reply" aria-live="polite"></pre></article></main>
<script>
const data=__SNAPSHOT__;
const el=id=>document.getElementById(id);
el("date").textContent="US close · "+data.day;
el("count").textContent=data.count;
for(const symbol of Object.keys(data.details)){const option=document.createElement("option");option.value=symbol;el("tickers").append(option)}
function show(text){
 const symbol=text.trim().toUpperCase().replace(/^\/SCAN(?:\s+|$)/,"").replace(".","-");
 el("cmd").textContent=("/scan "+symbol).trim();
 el("reply").textContent=symbol?(Object.hasOwn(data.details,symbol)?data.details[symbol]:"Ticker outside this snapshot. Choose a symbol from the list."):data.daily;
 for(const b of document.querySelectorAll("nav button"))b.classList.toggle("active",b.dataset.symbol===symbol);
}
for(const s of data.buttons){const b=document.createElement("button");b.dataset.symbol=s;b.textContent=s||"Daily report";b.onclick=()=>{el("ask").value="";show(s)};document.querySelector("nav").append(b)}
document.querySelector("form").onsubmit=e=>{e.preventDefault();show(el("ask").value);el("ask").select()};show("");
</script></body></html>"""


def render(q):
    rows = q["results"]
    data = {
        "day": q["day"],
        "daily": summary(q),
        "details": {s: detail(r) for s, r in rows.items()},
        "count": f"{len(rows)} symbols screened. {sum('score' in r for r in rows.values())} complete scores. {len(q['top'])} shortlisted for entry research.",
        "buttons": list(
            dict.fromkeys(["", *(["AMZN"] if "AMZN" in rows else []), *q["top"], *q["watch"]])
        ),
    }
    return PAGE.replace("__SNAPSHOT__", json.dumps(data, ensure_ascii=True).replace("<", r"\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path, default=Path(".state/recent.json"))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(read(args.report)), encoding="utf8")
