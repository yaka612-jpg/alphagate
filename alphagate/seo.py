"""Programmatic 8-Language SSR SEO Pages (/report/<lang>/<token>) & Sitemap Generator."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from typing import Any

from .i18n import LANG_META, SUPPORTED_LANGS, UI_STRINGS, get_ui_strings, resolve_lang


def render_seo_token_report_html(
    preview: dict[str, Any],
    lang: str,
    base_url: str,
    url_token: str | None = None,
) -> str:
    """Render a fast, zero-JS-required, Google-indexable localized token safety & swap page."""
    norm = resolve_lang(query_lang=lang)
    ui = UI_STRINGS[norm]
    base = base_url.rstrip("/")
    raw_symbol = str(preview.get("symbol") or "TOKEN").strip()
    symbol = raw_symbol.lstrip("$").strip() or "TOKEN"
    slug_raw = (url_token if url_token is not None else symbol).strip()
    slug_raw = slug_raw.lstrip("$").strip() or symbol
    url_slug = urllib.parse.quote(slug_raw, safe="._-")
    home_href = "/" if norm == "en" else f"/{norm}"
    mint = str(preview.get("mint") or "")
    score = int(preview.get("safety_score") or 0)
    guard = str(preview.get("swap_guard") or "WARN")
    tvl = float(preview.get("tvl_usd") or 0.0)
    price = float(preview.get("price_usd") or 0.0)
    verdict = ui["verdict"].get(guard, guard)

    title = html.escape(ui["seo_title_tpl"].format(symbol=symbol))
    desc = html.escape(ui["seo_desc_tpl"].format(symbol=symbol, score=score, guard=verdict))
    summary = html.escape(str(preview.get("localized_summary") or ""))

    hreflang_tags = "\n".join(
        f'  <link rel="alternate" hreflang="{code}" href="{base}/report/{code}/{url_slug}" />'
        for code in SUPPORTED_LANGS
    )
    lang_pills = "".join(
        f'<a class="pill{" active" if code == norm else ""}" href="/report/{code}/{url_slug}">'
        f'{LANG_META[code]["flag"]} {LANG_META[code]["label"]}</a>'
        for code in SUPPORTED_LANGS
    )

    guard_color = "#10b981" if guard == "ALLOW" else ("#f59e0b" if guard == "WARN" else "#ef4444")
    dq = preview.get("data_quality") or {}
    unv = "⚠️ Unverified"
    market_ok = dq.get("market_verified", True)
    price_s = f"${price:.6g}" if market_ok else unv
    tvl_s = f"${tvl:,.0f}" if market_ok else unv
    t10 = preview.get("top10_whales_pct")
    whales_s = f"{float(t10):.1f}%" if t10 is not None else ("N/A" if dq.get("whales_verified") else unv)
    if dq.get("mint_verified", True):
        auth_s = (
            f'{"⚠️ Active" if preview.get("mint_authority") else "✅ Revoked"} / '
            f'{"⚠️ Active" if preview.get("freeze_authority") else "✅ Revoked"}'
        )
    else:
        auth_s = unv
    slip_raw = preview.get("est_exit_slippage_bps")
    slip_s = f"{float(slip_raw) / 100.0:.2f}%" if slip_raw is not None else unv
    swap_info = preview.get("monetized_swap") or {}
    term_url = f"{base}/{norm}?token={urllib.parse.quote(mint or symbol)}"
    phantom_deep_url = (
        f"https://phantom.app/ul/browse/{urllib.parse.quote(term_url + '&inapp=1', safe='')}"
        f"?ref={urllib.parse.quote(base, safe='')}"
    )
    plinks = preview.get("partner_links") or {}
    cfg_refs = plinks.get("configured") or plinks.get("referral_codes_configured") or {}
    partner_btns: list[str] = []
    if cfg_refs.get("axiom"):
        partner_btns.append(
            f'<a class="btn secondary" href="{html.escape(str(plinks.get("axiom_web_url") or f"https://axiom.trade/t/{mint}"))}" target="_blank" rel="noopener">💠 Trade on Axiom (-10% Fee)</a>'
        )
    if cfg_refs.get("trojan"):
        partner_btns.append(
            f'<a class="btn secondary" href="{html.escape(str(plinks.get("trojan_tg_url") or "https://t.me/solana_trojanbot"))}" target="_blank" rel="noopener">🐴 Snipe on Trojan (-10% Fee)</a>'
        )
    if cfg_refs.get("gmgn"):
        partner_btns.append(
            f'<a class="btn secondary" href="{html.escape(str(plinks.get("gmgn_web_url") or f"https://gmgn.ai/sol/token/{mint}"))}" target="_blank" rel="noopener">⚡ Trade on GMGN</a>'
        )
    if cfg_refs.get("bullx"):
        partner_btns.append(
            f'<a class="btn secondary" href="{html.escape(str(plinks.get("bullx_web_url") or f"https://neo.bullx.io/terminal?chainId=1399811149&address={mint}"))}" target="_blank" rel="noopener">🐂 BullX Neo (-10% Fee)</a>'
        )
    if swap_info.get("enabled"):
        swap_cta_html = (
            f'<a class="btn secondary" href="{html.escape(phantom_deep_url)}" '
            f'rel="noopener">👻 Phantom App (0.5% fee)</a>'
            + "".join(partner_btns)
        )
    else:
        swap_cta_html = f'<div class="block-banner">{html.escape(ui["block_no_swap"])}</div>'

    json_ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Dataset",
            "name": ui["seo_title_tpl"].format(symbol=symbol),
            "description": ui["seo_desc_tpl"].format(symbol=symbol, score=score, guard=verdict),
            "url": f"{base}/report/{norm}/{url_slug}",
            "inLanguage": norm,
            "creator": {"@type": "Organization", "name": "AlphaGate"},
        },
        ensure_ascii=False,
    )

    return f"""<!doctype html>
<html lang="{norm}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{title}</title>
  <meta name="description" content="{desc}" />
  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="AlphaGate" />
  <meta property="og:title" content="{title}" />
  <meta property="og:description" content="{desc}" />
  <meta property="og:url" content="{base}/report/{norm}/{url_slug}" />
  <meta property="og:image" content="{base}/static/og-banner.jpg" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:site" content="@AlphaGateSol" />
  <meta name="twitter:title" content="{title}" />
  <meta name="twitter:description" content="{desc}" />
  <meta name="twitter:image" content="{base}/static/og-banner.jpg" />
  <link rel="icon" href="/favicon.ico" />
  <link rel="apple-touch-icon" href="/static/logo.png" />
  <link rel="canonical" href="{base}/report/{norm}/{url_slug}" />
{hreflang_tags}
  <link rel="alternate" hreflang="x-default" href="{base}/report/en/{url_slug}" />
  <script type="application/ld+json">{json_ld}</script>
  <style>
    body{{margin:0;background:#090d16;color:#e5eefc;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;line-height:1.55}}
    .wrap{{max-width:860px;margin:0 auto;padding:24px 18px 60px}}
    .topbar{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;margin-bottom:24px}}
    .brand{{display:inline-flex;align-items:center;gap:8px;color:#38bdf8;font-weight:800;font-size:1.15rem;text-decoration:none}}
    .brand-logo{{width:28px;height:28px;border-radius:7px;display:block}}
    .langs{{display:flex;flex-wrap:wrap;gap:6px}}
    .pill{{padding:4px 9px;border-radius:999px;background:#131c2e;color:#cbd5e1;text-decoration:none;font-size:.82rem;border:1px solid #24324d}}
    .pill.active{{background:#1d4ed8;color:#fff;border-color:#3b82f6}}
    .card{{background:#101827;border:1px solid #1e2d47;border-radius:16px;padding:24px;margin-bottom:18px}}
    .badge{{display:inline-block;padding:5px 12px;border-radius:999px;font-weight:700;font-size:.85rem;background:{guard_color}22;color:{guard_color};border:1px solid {guard_color}}}
    .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}}
    .stat{{background:#0b1120;border:1px solid #1e293b;border-radius:12px;padding:14px}}
    .stat small{{color:#94a3b8;display:block;font-size:.78rem}}
    .stat strong{{font-size:1.25rem;color:#f8fafc}}
    .actions{{display:flex;flex-wrap:wrap;gap:12px;margin-top:20px}}
    .btn{{display:inline-block;padding:12px 18px;border-radius:10px;text-decoration:none;font-weight:700;font-size:.95rem}}
    .btn.primary{{background:#10b981;color:#052e16}}
    .btn.secondary{{background:#1e293b;color:#38bdf8;border:1px solid #334155}}
    .block-banner{{padding:12px 16px;border-radius:10px;background:#7f1d1d55;border:1px solid #ef4444;color:#fecaca;font-weight:600}}
    code{{background:#0b1120;padding:3px 7px;border-radius:6px;color:#93c5fd;font-size:.85rem;word-break:break-all}}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="topbar">
      <a class="brand" href="{home_href}"><img class="brand-logo" src="/static/logo.png" alt="AlphaGate" width="28" height="28" /><span>AlphaGate</span></a>
      <div class="langs">{lang_pills}</div>
    </div>
    <div class="card">
      <span class="badge">{html.escape(verdict)} · {score}/100</span>
      <h1 style="margin:12px 0 6px">{html.escape(symbol)} ({html.escape(str(preview.get("name") or symbol))})</h1>
      <p style="margin:0 0 14px;color:#94a3b8">Mint: <code>{html.escape(mint)}</code></p>
      <p>{summary}</p>
      <div class="grid">
        <div class="stat"><small>Safety Score</small><strong>{score} / 100</strong></div>
        <div class="stat"><small>Price (USD)</small><strong>{price_s}</strong></div>
        <div class="stat"><small>Top Pool TVL</small><strong>{tvl_s}</strong></div>
        <div class="stat"><small>Top-10 Whales</small><strong>{whales_s}</strong></div>
        <div class="stat"><small>Mint / Freeze Auth</small><strong>{auth_s}</strong></div>
        <div class="stat"><small>Est. Exit Slippage ($5K)</small><strong>{slip_s}</strong></div>
      </div>
      <div class="actions">
        <a class="btn primary" href="/{norm}?token={html.escape(mint or symbol)}">⚡ {html.escape(ui["cta_swap_safe"])} (Buy / Sell)</a>
        <a class="btn secondary" href="/{norm}?token={html.escape(mint or symbol)}&amp;unlock=1">🔓 $0.02 Insider Dossier (0 Gas)</a>
        {swap_cta_html}
      </div>
      <p style="margin:18px 0 0;color:#94a3b8;font-size:.82rem">NFA / DYOR — Safety scores are automated on-chain heuristics, not investment advice. Swaps executed via AlphaGate include a 0.5% platform fee shown in your wallet before signing.</p>
    </div>
  </div>
</body>
</html>"""


def render_localized_index_html(template_html: str, lang: str, base_url: str) -> str:
    """Inject language-specific <html lang>, <title>, <meta description>, canonical & hreflang tags into index.html."""
    norm = resolve_lang(query_lang=lang)
    ui = get_ui_strings(norm)
    base = base_url.rstrip("/")
    canon_url = f"{base}/" if norm == "en" else f"{base}/{norm}"

    head_links = [
        f'  <meta property="og:url" content="{html.escape(canon_url)}" />',
        f'  <link rel="canonical" href="{html.escape(canon_url)}" />',
        f'  <link rel="alternate" hreflang="en" href="{html.escape(base)}/" />',
    ]
    for code in SUPPORTED_LANGS:
        if code != "en":
            head_links.append(f'  <link rel="alternate" hreflang="{code}" href="{html.escape(base)}/{code}" />')
    head_links.append(f'  <link rel="alternate" hreflang="x-default" href="{html.escape(base)}/" />')
    links_block = "\n".join(head_links)

    out = template_html.replace('<html lang="en">', f'<html lang="{norm}">', 1)
    og_img = html.escape(f"{base}/static/og-banner.jpg")
    out = out.replace("https://alphagate402.xyz/static/og-banner.jpg", og_img)
    if norm != "en":
        hero_title = str(ui.get("simple_hero_title") or "AlphaGate Solana Token Safety Check")
        hero_sub = str(ui.get("simple_hero_sub") or "")
        esc_title = html.escape(hero_title)
        esc_sub = html.escape(hero_sub)
        loc_page_title = f"{esc_title} | AlphaGate Solana"
        out = re.sub(
            r"<title>.*?</title>",
            f"<title>{loc_page_title}</title>",
            out,
            count=1,
            flags=re.S,
        )
        out = re.sub(
            r'<meta property="og:title" content="[^"]*"\s*/>',
            f'<meta property="og:title" content="{loc_page_title}" />',
            out,
            count=1,
        )
        out = re.sub(
            r'<meta name="twitter:title" content="[^"]*"\s*/>',
            f'<meta name="twitter:title" content="{loc_page_title}" />',
            out,
            count=1,
        )
        if esc_sub:
            out = re.sub(
                r'<meta name="description" content="[^"]*"\s*/>',
                f'<meta name="description" content="{esc_sub}" />',
                out,
                count=1,
            )
            out = re.sub(
                r'<meta property="og:description" content="[^"]*"\s*/>',
                f'<meta property="og:description" content="{esc_sub}" />',
                out,
                count=1,
            )
            out = re.sub(
                r'<meta name="twitter:description" content="[^"]*"\s*/>',
                f'<meta name="twitter:description" content="{esc_sub}" />',
                out,
                count=1,
            )
            out = re.sub(
                r'<p id="simple-hero-sub" class="hero-sub">.*?</p>',
                f'<p id="simple-hero-sub" class="hero-sub">{esc_sub}</p>',
                out,
                count=1,
                flags=re.S,
            )
        out = re.sub(
            r'<h1 id="simple-hero-title">.*?</h1>',
            f'<h1 id="simple-hero-title">{esc_title}</h1>',
            out,
            count=1,
            flags=re.S,
        )
    out = out.replace("</head>", f"{links_block}\n</head>", 1)
    return out


def render_sitemap_xml(base_url: str, token_symbols: list[str]) -> str:
    """Generate XML sitemap covering canonical homepages and 8 x N localized token reports."""
    base = base_url.rstrip("/")
    clean_syms: list[str] = []
    seen_upper: set[str] = set()
    for raw in token_symbols:
        s = str(raw or "").strip().lstrip("$").strip()
        up = s.upper()
        if not s or up in seen_upper:
            continue
        seen_upper.add(up)
        clean_syms.append(urllib.parse.quote(s, safe="._-"))
    urls: list[str] = [f"  <url><loc>{base}/</loc><priority>1.0</priority></url>"]
    for lang in SUPPORTED_LANGS:
        if lang != "en":
            urls.append(f"  <url><loc>{base}/{lang}</loc><priority>0.9</priority></url>")
    for lang in SUPPORTED_LANGS:
        for slug in clean_syms:
            urls.append(f"  <url><loc>{base}/report/{lang}/{slug}</loc><priority>0.8</priority></url>")
    body = "\n".join(urls)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n"
        "</urlset>\n"
    )
