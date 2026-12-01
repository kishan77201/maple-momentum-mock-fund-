"""Shared look for the generated pages (dashboard and letters), matching site/index.html.

Palette: night #0E2620, spruce #1E4A3D, sap #B08D3C, oxblood #8A3429, page #F6F7F4.
Type: Libre Caslon Display for headings, IBM Plex Sans for text and figures.
"""
from __future__ import annotations

import html

FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link href="https://fonts.googleapis.com/css2?family=Libre+Caslon+Display'
         '&family=IBM+Plex+Sans:wght@400;500;600&display=swap" rel="stylesheet">')

CSS = """
:root{--night:#0E2620;--spruce:#1E4A3D;--ink:#14201C;--muted:#5D6964;--rule:#DADFDB;--page:#F6F7F4;
  --sap:#B08D3C;--oxblood:#8A3429;--mist:#9AA6A1;
  --serif:"Libre Caslon Display","Times New Roman",serif;--sans:"IBM Plex Sans",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:400 1rem/1.65 var(--sans);-webkit-font-smoothing:antialiased}
a{color:var(--spruce);text-underline-offset:.2em;text-decoration-thickness:1px}
a:focus-visible{outline:2px solid var(--sap);outline-offset:3px}
.band{background:var(--night);color:#E9EEEB}
.bar{max-width:1100px;margin:auto;padding:22px 32px;display:flex;justify-content:space-between;align-items:center;gap:16px}
.brand{display:flex;align-items:center;gap:12px;color:#fff;text-decoration:none}
.seal{width:34px;height:34px;border:1px solid var(--sap);display:grid;place-items:center;font:400 1.3rem/1 var(--serif);color:#fff;padding-top:3px}
.word{font:600 .78rem/1.25 var(--sans);letter-spacing:.22em;text-transform:uppercase}
.bar .back{color:rgba(233,238,235,.85);font:500 .9rem var(--sans);text-decoration:none;border:1px solid rgba(176,141,60,.7);padding:7px 14px}
.bar .back:hover{color:#fff;background:rgba(176,141,60,.14)}
.betabar{background:#0A1C18;color:#D9C38F;font:500 .86rem/1.5 var(--sans);padding:9px 32px;text-align:center;border-bottom:1px solid rgba(176,141,60,.35)}
main{max-width:1100px;margin:auto;padding:48px 32px 72px}
h1{font:400 clamp(2rem,4vw,2.9rem)/1.1 var(--serif);margin:0 0 10px}
h2{font:400 1.6rem/1.2 var(--serif);margin:56px 0 14px}
h3{font:600 1.02rem var(--sans);margin:28px 0 8px}
.sub{color:var(--muted);margin:0 0 32px;max-width:62em}
.cards{display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--ink)}
.card{padding:18px 18px 20px 0;border-bottom:1px solid var(--rule)}
.card:not(:nth-child(4n+1)){padding-left:18px;border-left:1px solid var(--rule)}
.k{color:var(--muted);font:500 .8rem var(--sans)} .v{font:400 1.7rem/1.2 var(--serif);margin-top:6px;font-variant-numeric:tabular-nums}
svg.chart{width:100%;height:auto;background:#fff;border:1px solid var(--rule)}
.grid{stroke:#E6E9E5} .axis{fill:var(--muted);font:11px var(--sans)}
.fund{fill:none;stroke:var(--spruce);stroke-width:2.2} .bench{fill:none;stroke:var(--mist);stroke-width:1.6}
.legend{font:500 .85rem var(--sans);color:var(--muted)}
.legend span{display:inline-block;width:18px;height:2px;margin:0 6px 4px 14px;vertical-align:middle}
.wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;border-top:1px solid var(--ink);font:400 .92rem/1.5 var(--sans);font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:10px 12px 10px 0;border-bottom:1px solid var(--rule);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:.82rem}
.n{text-align:right;white-space:nowrap}
.neg{color:var(--oxblood)}
footer{color:var(--muted);font-size:.86rem;margin-top:56px;padding-top:20px;border-top:1px solid var(--rule);max-width:62em}
article{max-width:46em;font-size:1.04rem;line-height:1.75}
article h1{margin-bottom:24px} article h2{margin-top:2.2em}
article table{font-size:.9rem;line-height:1.45}
@media (max-width:760px){.bar,main{padding-left:20px;padding-right:20px}.cards{grid-template-columns:1fr 1fr}
  .card,.card:not(:nth-child(4n+1)){padding:14px 12px 14px 0;border-left:0}
  .card:nth-child(even){padding-left:14px;border-left:1px solid var(--rule)} .v{font-size:1.4rem}}
"""


def header(back_href: str, back_label: str, home_href: str = "index.html") -> str:
    return (f'<header class="band"><div class="bar"><a class="brand" href="{html.escape(home_href)}">'
            '<span class="seal" aria-hidden="true">M</span><span class="word">Maple Momentum</span></a>'
            f'<a class="back" href="{html.escape(back_href)}">{html.escape(back_label)}</a></div></header>')


def page(title: str, body: str, back_href: str, back_label: str, home_href: str = "index.html",
         beta_note: str = "") -> str:
    beta = f'<div class="betabar">{beta_note}</div>' if beta_note else ""
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><meta name="theme-color" content="#0E2620">{FONTS}'
            f'<style>{CSS}</style></head><body>{beta}{header(back_href, back_label, home_href)}'
            f'<main>{body}</main></body></html>')
