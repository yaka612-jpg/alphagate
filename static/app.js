(() => {
  const SUPPORTED = ["en", "zh-TW", "zh-CN", "vi", "ko", "es", "pt-BR", "ru"];
  const pathSeg = window.location.pathname.replace(/^\/+|\/+$/g, "");
  const params = new URLSearchParams(window.location.search);
  let currentLang = SUPPORTED.includes(params.get("lang"))
    ? params.get("lang")
    : (SUPPORTED.includes(pathSeg) ? pathSeg : "en");
  let uiStrings = null;

  const $ = (id) => document.getElementById(id);

  function authHeaders() {
    const k = ($("active-api-key")?.value || "").trim();
    const h = { "X-AlphaGate-Lang": currentLang };
    if (k) h["Authorization"] = `Bearer ${k}`;
    return h;
  }

  async function loadHealth() {
    const res = await fetch("/api/health");
    const data = await res.json();
    const rev = data.revenue || {};
    $("goal-text").textContent = `$${(rev.combined_projected_usd_30d || 0).toFixed(2)} / $${(rev.monthly_target_usdc || 220).toFixed(2)}`;
    $("cache-pill").textContent = `Cache ${rev.cache_hit_rate_pct || 0}%`;
    if (!data.live_wallet_configured) {
      $("wallet-warn").classList.remove("hidden");
    }
    const chips = $("quick-chips");
    chips.innerHTML = "";
    ["BONK", "SOL", "WIF", "JUP", "NVDAx", "TSLAx", "USDY"].forEach((sym) => {
      const btn = document.createElement("span");
      btn.className = "chip btn-chip";
      btn.textContent = sym;
      btn.onclick = () => {
        $("token-input").value = sym;
        runQuickAudit();
      };
      chips.appendChild(btn);
    });
    renderSeoAndMcp(data);
  }

  async function loadI18n(lang) {
    currentLang = lang;
    const res = await fetch(`/api/i18n?lang=${encodeURIComponent(lang)}`);
    uiStrings = await res.json();
    $("brand-tagline").textContent = uiStrings.brand_tagline;
    $("hero-title").textContent = uiStrings.hero_title;
    $("hero-sub").textContent = uiStrings.hero_sub;
    $("goal-label").textContent = uiStrings.goal_label;
    $("tab-btn-guard").textContent = uiStrings.tab_guard;
    $("tab-btn-alpha").textContent = uiStrings.tab_alpha;
    $("tab-btn-keys").textContent = uiStrings.tab_keys;
    $("tab-btn-growth").textContent = uiStrings.tab_growth;
    $("btn-scan").textContent = uiStrings.cta_scan;
    $("btn-unlock-dossier").textContent = uiStrings.cta_unlock_x402;
    $("btn-build-credits").textContent = uiStrings.cta_buy_credits;
    $("btn-build-pro").textContent = uiStrings.cta_buy_pro;

    const bar = $("lang-bar");
    bar.innerHTML = "";
    (uiStrings.languages || []).forEach((item) => {
      const b = document.createElement("button");
      b.className = `lang-btn ${item.code === currentLang ? "active" : ""}`;
      b.textContent = `${item.flag} ${item.label}`;
      b.onclick = () => {
        loadI18n(item.code).then(() => {
          runQuickAudit();
          loadAlphaPreviews();
        });
      };
      bar.appendChild(b);
    });
  }

  async function runQuickAudit() {
    const token = ($("token-input").value || "BONK").trim();
    const box = $("guard-result");
    box.classList.remove("hidden");
    box.innerHTML = `<div class="muted">Scanning ${token}...</div>`;
    const res = await fetch(`/api/free/quick-audit?token=${encodeURIComponent(token)}&lang=${encodeURIComponent(currentLang)}`);
    const data = await res.json();
    if (!res.ok) {
      box.innerHTML = `<div class="chip block">${data.error || "Error"}</div>`;
      return;
    }
    const guardCls = (data.swap_guard || "WARN").toLowerCase();
    const swap = data.monetized_swap || {};
    const swapBtn = swap.enabled
      ? `<button class="btn primary" id="btn-do-swap">${uiStrings?.cta_swap_safe || "Safe Swap"} (${swap.platform_fee_bps} bps Guard)</button>
         <a class="btn secondary" href="${data.seo_report_url}" target="_blank">SSR SEO Page (${currentLang})</a>`
      : `<span class="chip block">${uiStrings?.block_no_swap || "Swap Blocked"}</span>`;

    box.innerHTML = `
      <div class="card-head">
        <h3>${data.symbol} (${data.name})</h3>
        <span class="chip ${guardCls}">${data.swap_guard} · ${data.safety_score}/100</span>
      </div>
      <p>${data.localized_summary}</p>
      <p class="muted">Mint: <code>${data.mint}</code> · TVL: $${Number(data.tvl_usd || 0).toLocaleString()} · Source: ${data.data_source}</p>
      <div class="row" style="margin-top:12px">${swapBtn}</div>
      <pre id="swap-quote-out" class="codebox hidden" style="margin-top:12px"></pre>
    `;

    const doSwap = $("btn-do-swap");
    if (doSwap) {
      doSwap.onclick = async () => {
        const amt = Number($("swap-usd-input").value || 100);
        const sRes = await fetch("/api/swap/build", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ output_token: data.mint, amount_usd: amt, lang: currentLang }),
        });
        const sData = await sRes.json();
        const out = $("swap-quote-out");
        out.classList.remove("hidden");
        out.textContent = JSON.stringify(sData, null, 2);
        loadHealth();
      };
    }
  }

  async function unlockDossier() {
    const token = ($("token-input").value || "BONK").trim();
    const box = $("dossier-result");
    box.classList.remove("hidden");
    const res = await fetch(`/api/pro/dossier?token=${encodeURIComponent(token)}&lang=${encodeURIComponent(currentLang)}`, {
      headers: authHeaders(),
    });
    const data = await res.json();
    const badge = res.status === 402
      ? `<span class="chip warn">HTTP 402 x402 Payment Challenge</span>`
      : `<span class="chip allow">HTTP 200 Unlocked</span>`;
    box.innerHTML = `<div class="card-head"><h3>Full Trap Dossier (${token})</h3>${badge}</div><pre class="codebox">${JSON.stringify(data, null, 2)}</pre>`;
    loadHealth();
  }

  async function loadAlphaPreviews() {
    const [pqRes, rwaRes] = await Promise.all([
      fetch(`/api/free/polyquant-proof?lang=${encodeURIComponent(currentLang)}`),
      fetch(`/api/free/rwa-preview?lang=${encodeURIComponent(currentLang)}`),
    ]);
    const pq = await pqRes.json();
    const rwa = await rwaRes.json();

    const winsHtml = (pq.verified_profit_locks || [])
      .map((w) => `<div class="signal-row"><strong>${w.localized_headline}</strong><div class="muted">${w.reason} · Proof: <code>${w.order_proof}</code></div></div>`)
      .join("");
    $("polyquant-box").innerHTML = `
      <p class="muted">Source: <code>${pq.source}</code> · Shield: ${pq.protect_delay_sec}s · Locked fresh signals: <strong>${pq.locked_fresh_signals_count}</strong></p>
      ${winsHtml || '<div class="muted">No closed sells yet.</div>'}
    `;

    const rwaRows = (rwa.visible_assets || [])
      .map((a) => `<tr><td><strong>${a.symbol}</strong></td><td>$${a.dex_price_usd}</td><td>${a.spread_bps} bps</td><td><span class="chip">${a.signal}</span></td></tr>`)
      .join("");
    $("rwa-box").innerHTML = `
      <table><thead><tr><th>Asset</th><th>DEX</th><th>Spread</th><th>Signal</th></tr></thead><tbody>${rwaRows}</tbody></table>
      <p class="muted" style="margin-top:8px">+ ${rwa.locked_assets_count || 0} more tokenized equities locked (x402: ${rwa.unlock_x402_price_usdc} USDC)</p>
    `;
  }

  function renderSeoAndMcp(health) {
    const seoEl = $("seo-links");
    seoEl.innerHTML = "";
    [
      ["ko", "BONK"], ["vi", "NVDAx"], ["zh-TW", "SOL"], ["pt-BR", "WIF"],
      ["es", "TSLAx"], ["ru", "JUP"], ["zh-CN", "USDY"], ["en", "SPYx"],
    ].forEach(([l, s]) => {
      const a = document.createElement("a");
      a.className = "chip";
      a.href = `/report/${l}/${s}`;
      a.target = "_blank";
      a.textContent = `/report/${l}/${s}`;
      seoEl.appendChild(a);
    });
    const base = window.location.origin;
    $("mcp-snippet").textContent = JSON.stringify({
      mcpEndpoint: `${base}/mcp`,
      x402Manifest: `${base}/.well-known/x402.json`,
      payTo: health.merchant_wallet,
      curlPaidExample: `curl -H "X-Payment-Signature: <SOLANA_USDC_TX_SIG>" "${base}/api/pro/dossier?token=BONK&lang=ko"`,
    }, null, 2);
  }

  async function loadBroadcastPreview() {
    const res = await fetch("/api/broadcast/preview?token=BONK");
    const data = await res.json();
    const grid = $("broadcast-grid");
    grid.innerHTML = "";
    Object.entries(data.messages || {}).forEach(([lang, msg]) => {
      const pre = document.createElement("pre");
      pre.className = "codebox";
      pre.textContent = msg;
      grid.appendChild(pre);
    });
  }

  async function buildCheckout(plan) {
    $("purchase-plan").value = plan;
    const res = await fetch("/api/pay/build-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    });
    const data = await res.json();
    $("checkout-info").innerHTML = `
      Send <strong>${data.amount_usdc} USDC</strong> to <code>${data.recipient}</code> (Mint: <code>${data.usdc_mint}</code>)<br/>
      Solana Pay URI: <code>${data.solana_pay_uri}</code>
    `;
  }

  // Event bindings
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`panel-${btn.dataset.tab}`).classList.add("active");
    };
  });

  $("btn-scan").onclick = runQuickAudit;
  $("btn-unlock-dossier").onclick = unlockDossier;
  $("btn-build-credits").onclick = () => buildCheckout("credit_pack");
  $("btn-build-pro").onclick = () => buildCheckout("pro_monthly");
  $("btn-load-broadcast").onclick = loadBroadcastPreview;

  $("btn-polyquant-live").onclick = async () => {
    const res = await fetch(`/api/pro/polyquant-live?lang=${encodeURIComponent(currentLang)}`, { headers: authHeaders() });
    const data = await res.json();
    $("polyquant-box").innerHTML = `<pre class="codebox">${JSON.stringify(data, null, 2)}</pre>`;
  };
  $("btn-rwa-live").onclick = async () => {
    const res = await fetch(`/api/pro/rwa-arb?lang=${encodeURIComponent(currentLang)}`, { headers: authHeaders() });
    const data = await res.json();
    $("rwa-box").innerHTML = `<pre class="codebox">${JSON.stringify(data, null, 2)}</pre>`;
  };
  $("btn-clmm-run").onclick = async () => {
    const tok = ($("clmm-token").value || "SOL").trim();
    const cap = Number($("clmm-cap").value || 2000);
    const res = await fetch(`/api/pro/clmm-range?token=${encodeURIComponent(tok)}&capital_usd=${cap}&lang=${encodeURIComponent(currentLang)}`, { headers: authHeaders() });
    const data = await res.json();
    $("clmm-box").innerHTML = `<pre class="codebox">${JSON.stringify(data, null, 2)}</pre>`;
  };
  $("btn-check-key").onclick = async () => {
    const res = await fetch("/api/keys/status", { headers: authHeaders() });
    const data = await res.json();
    $("key-status-badge").textContent = res.ok ? `${data.plan}: ${data.credits_remaining} credits` : "Invalid Key";
  };
  $("btn-verify-purchase").onclick = async () => {
    const plan = $("purchase-plan").value;
    const tx_signature = ($("purchase-tx-sig").value || "").trim();
    const res = await fetch("/api/keys/purchase", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, tx_signature, lang: currentLang }),
    });
    const data = await res.json();
    const out = $("purchase-output");
    out.classList.remove("hidden");
    out.textContent = JSON.stringify(data, null, 2);
    if (res.ok && data.api_key) {
      $("active-api-key").value = data.api_key;
      $("key-status-badge").textContent = `${data.plan}: ${data.credits_remaining} credits`;
      loadHealth();
    }
  };

  if (params.get("token")) {
    $("token-input").value = params.get("token");
  }

  loadI18n(currentLang).then(() => {
    loadHealth();
    runQuickAudit();
    loadAlphaPreviews();
    loadBroadcastPreview();
  });
})();
