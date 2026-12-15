"""Self-contained, keyboard-navigable review of native exports and exchange realizations."""
from base64 import b64encode
from html import escape

from .architecture import project

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#edf3f6;color:#112e42;font:16px/1.5 system-ui,sans-serif}
main,header>div{width:min(1470px,94%);margin:auto}header{background:#102f44;color:white;padding:26px 0}
header small{color:#8ce4de;letter-spacing:.15em;font-weight:bold}h1,h2,p{margin:6px 0}h1{font-size:clamp(24px,3vw,36px)}
nav{display:grid;grid-template-columns:repeat(auto-fit,minmax(275px,1fr));gap:10px;margin:22px 0}
a{color:#045970;text-underline-offset:3px}nav a{background:white;padding:12px;text-decoration:none;border-radius:7px}
b{color:#05615c;margin-right:10px}a:hover{text-decoration:underline}a:focus-visible,summary:focus-visible{outline:3px solid #e27521}
section{background:white;border-radius:10px;padding:clamp(12px,2vw,30px);margin-bottom:24px;box-shadow:0 2px 7px #112e4214}
section:target,article:target{outline:3px solid #21857e}section>a{float:right}h2{font-size:21px}
figure{margin:22px 0 14px;overflow:auto;border-block:1px solid #d4e2e7;padding:20px 0}
img{display:block;max-width:100%;margin:auto}button,summary{cursor:pointer;font:inherit;color:#045970}
button{padding:6px 12px;background:#edf6f8;border:1px solid #a4c4cc;border-radius:6px}
button[aria-pressed=true]+figure img{max-width:none}article{padding:12px;display:grid;grid-template-columns:2fr 3fr 2fr;gap:14px}
article:nth-child(odd){background:#f2f7fa}code{font-size:12px;overflow-wrap:anywhere;display:block;color:#425e70}
article a{display:block}summary{margin:14px 0}section>code{margin-bottom:12px}
@media(max-width:780px){article{grid-template-columns:1fr;gap:4px}h2{clear:both}}
@media print{nav,button,section>a{display:none}section{break-before:page}img{max-width:100%!important}}
"""


def render(folder, plan, outcomes, context):
    nodes, relations, _ = project(context)
    flows = {r["id"]:r for r in relations if r["type"] == "FunctionalExchange"}
    views = plan["views"]
    index = {}
    for view in views:
        for eid in view.get("exchanges", []):
            if eid in flows:
                index.setdefault(eid, view["key"] + "-" + eid)
    ids = {item["operation"]:item["id"] for item in outcomes}
    parts = [f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,"><title>Capella diagram review</title><style>{STYLE}</style>
<header id="top"><div><small>SEH &nbsp; / &nbsp; CAPELLA &nbsp; / &nbsp; DRAFT</small>
<h1>Architecture diagram review</h1><p>{len(views)} native views &middot; {len(index)} distinct exchanges</p>
<p>{' &middot; '.join(map(escape, plan['requirement_ids']))}</p></div></header>
<main><nav aria-label="Jump to diagram">"""]
    for view in views:
        parts.append(f'<a href="#{view["key"]}"><b>{view["layer"]}</b>{escape(view["title"])}</a>')
    parts.append('</nav><p>Follow linked exchanges between layers. Links use native realization IDs. '
                 'Review and behavioral verification are pending.</p>')
    for view in views:
        key = view["key"]
        title = escape(view["title"])
        png = b64encode((folder/(key+".png")).read_bytes()).decode()
        exchanges = [eid for eid in view.get("exchanges", []) if eid in flows]
        parts.append(f"""<section id="{key}"><a href="#top">All views &uarr;</a>
<h2><b>{view['layer']}</b>{title}</h2><code>Capella descriptor {escape(ids[key])}</code>
<button aria-pressed="false" onclick="this.setAttribute('aria-pressed',this.getAttribute('aria-pressed')!='true')">Actual size</button>
<figure tabindex="0" aria-label="Scrollable diagram"><img alt="{title}. Connections listed below." src="data:image/png;base64,{png}"></figure>
<details open><summary>{len(exchanges)} exchanges and cross-layer links</summary>""")
        for eid in exchanges:
            flow = flows[eid]
            links = []
            for direction in ("realizes","realized_by"):
                for link in flow.get(direction, []):
                    other = link["exchange"]
                    if other in index:
                        label = flows[other]["layer"]+" / "+escape(flows[other]["name"])
                        links.append(f'<a href="#{index[other]}" title="{escape(link["id"])}">{label}</a>')
            source, target = (escape(nodes[flow[side]]["name"]) for side in ("source","target"))
            parts.append(f"""<article id="{key}-{eid}"><div><strong>{escape(flow['name'])}</strong>
<code>{escape(eid)}</code></div><div>{source} &rarr; {target}</div><div>{''.join(links)}</div></article>""")
        parts.append("</details></section>")
    parts.append("""</main><script>
function reveal(){const el=document.getElementById(location.hash.slice(1));if(el&&el.closest('details')){
el.closest('details').open=true;el.scrollIntoView()}}
addEventListener('hashchange',reveal);reveal()
</script></html>""")
    (folder/"index.html").write_text("".join(parts), encoding="utf-8")
