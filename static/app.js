(() => {
  const SUPPORTED = ["en", "zh-TW", "zh-CN", "vi", "ko", "es", "pt-BR", "ru"];
  const pathSeg = window.location.pathname.replace(/^\/+|\/+$/g, "");
  const params = new URLSearchParams(window.location.search);
  let currentLang = SUPPORTED.includes(params.get("lang"))
    ? params.get("lang")
    : (SUPPORTED.includes(pathSeg) ? pathSeg : "en");
  let uiStrings = null;
  let walletPubkey = "";

  const $ = (id) => document.getElementById(id);

  function getPhantom() {
    const p = window.phantom?.solana || window.solana;
    return p && p.isPhantom ? p : null;
  }

  async function connectPhantom() {
    const provider = getPhantom();
    if (!provider) {
      alert("Phantom wallet not detected. Install Phantom browser extension or paste a Solana USDC tx signature manually.");
      return null;
    }
    const resp = await provider.connect();
    walletPubkey = resp.publicKey.toString();
    $("btn-connect-wallet").textContent = `👻 ${walletPubkey.slice(0, 4)}...${walletPubkey.slice(-4)}`;
    return { provider, pubkey: walletPubkey };
  }

  async function payUsdcWithPhantom(plan, statusEl) {
    const conn = await connectPhantom();
    if (!conn) return null;
    if (statusEl) statusEl.textContent = "Building unsigned Solana USDC transaction...";
    const txRes = await fetch("/api/pay/build-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, payer: conn.pubkey }),
    });
    const txData = await txRes.json();
    if (!txData.transaction) {
      if (statusEl) statusEl.textContent = `Use Solana Pay URI (${txData.amount_usdc} USDC to ${txData.recipient}): ${txData.solana_pay_uri}`;
      return null;
    }
    if (statusEl) statusEl.textContent = `Approve ${txData.amount_usdc} USDC in Phantom...`;
    const { Transaction } = await import("https://esm.sh/@solana/web3.js@1.95.8");
    const rawBytes = Uint8Array.from(atob(txData.transaction), (c) => c.charCodeAt(0));
    const tx = Transaction.from(rawBytes);
    const signed = await conn.provider.signAndSendTransaction(tx);
    const sig = signed.signature;
    if (statusEl) statusEl.textContent = `Submitted (${sig.slice(0, 12)}...). Confirming on Solana...`;
    return sig;
  }

  function authHeaders(extraSig = "") {
    const k = ($("active-api-key")?.value || "").trim();
    const h = { "X-AlphaGate-Lang": currentLang };
    if (k) h["Authorization"] = `Bearer ${k}`;
    if (extraSig) h["X-Payment-Signature"] = extraSig;
    return h;
  }

  function renderPaidOr402(container, title, url, plan, priceUsdc, status, data) {
    if (status !== 402) {
      const cls = status === 200 ? "allow" : "block";
      container.innerHTML = `<div class="card-head"><h3>${title}</h3><span class="chip ${cls}">HTTP ${status} Unlocked</span></div><pre class="codebox">${JSON.stringify(data, null, 2)}</pre>`;
      loadHealth();
      return;
    }
    const uid = `x402-${Math.random().toString(36).slice(2, 8)}`;
    container.innerHTML = `
      <div class="card-head">
        <h3>${title}</h3>
        <span class="chip warn">HTTP 402 · ${priceUsdc} USDC</span>
      </div>
      <div class="row" style="margin-bottom:10px">
        <button class="btn primary" id="${uid}-phantom">⚡ Pay ${priceUsdc} USDC with Phantom &amp; Unlock</button>
        <input id="${uid}-sig" type="text" placeholder="Or paste Solana USDC tx signature..." />
        <button class="btn accent" id="${uid}-verify">Unlock with Sig</button>
      </div>
      <div id="${uid}-status" class="muted" style="margin-bottom:8px">Send ${priceUsdc} USDC to <code>${data.accepts?.[0]?.payTo || ""}</code> or click Phantom 1-click pay above.</div>
      <pre class="codebox">${JSON.stringify(data, null, 2)}</pre>
    `;

    const unlockWithSig = async (sig) => {
      const stEl = $(`${uid}-status`);
      for (let i = 0; i < 8; i++) {
        const r = await fetch(url, { headers: authHeaders(sig) });
        const j = await r.json();
        if (r.status === 200) {
          renderPaidOr402(container, title, url, plan, priceUsdc, 200, j);
          return;
        }
        if (stEl) stEl.textContent = `Confirming on Solana RPC (attempt ${i + 1}/8): ${j.error || "waiting..."}`;
        await new Promise((ok) => setTimeout(ok, 2000));
      }
    };

    $(`${uid}-phantom`).onclick = async () => {
      try {
        const sig = await payUsdcWithPhantom(plan, $(`${uid}-status`));
        if (sig) await unlockWithSig(sig);
      } catch (err) {
        $(`${uid}-status`).textContent = `Phantom error: ${err.message}`;
      }
    };
    $(`${uid}-verify`).onclick = async () => {
      const sig = ($(`${uid}-sig`).value || "").trim();
      if (!sig) return;
      await unlockWithSig(sig);
    };
  }

  async function loadHealth() {
    const res = await fetch("/api/health");
    const data = await res.json();
    const rev = data.revenue || {};
    $("goal-text").textContent = `$${(rev.combined_projected_usd_30d || 0).toFixed(2)} / $${(rev.monthly_target_usdc || 220).toFixed(2)}`;
    $("cache-pill").textContent = `Cache ${rev.cache_hit_rate_pct || 0}%`;
    if (!data.live_wallet_configured) $("wallet-warn").classList.remove("hidden");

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
    $("btn-build-credits").textContent = `⚡ ${uiStrings.cta_buy_credits}`;
    $("btn-build-pro").textContent = `⚡ ${uiStrings.cta_buy_pro}`;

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
          loadTrendingSeo();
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
          body: JSON.stringify({ output_token: data.mint, amount_usd: amt, user_public_key: walletPubkey || null, lang: currentLang }),
        });
        const sData = await sRes.json();
        const out = $("swap-quote-out");
        out.classList.remove("hidden");
        out.textContent = JSON.stringify(sData, null, 2);
        const txB64 = sData?.swap?.swap_transaction_b64;
        if (txB64 && getPhantom()) {
          try {
            const { VersionedTransaction } = await import("https://esm.sh/@solana/web3.js@1.95.8");
            const rawBytes = Uint8Array.from(atob(txB64), (c) => c.charCodeAt(0));
            const vtx = VersionedTransaction.deserialize(rawBytes);
            await getPhantom().signAndSendTransaction(vtx);
          } catch (e) {
            out.textContent += `\n\nPhantom Swap Note: ${e.message}`;
          }
        }
        loadHealth();
      };
    }
  }

  async function unlockDossier() {
    const token = ($("token-input").value || "BONK").trim();
    const box = $("dossier-result");
    box.classList.remove("hidden");
    const url = `/api/pro/dossier?token=${encodeURIComponent(token)}&lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    const data = await res.json();
    renderPaidOr402(box, `Full Trap Dossier (${token})`, url, "x402_dossier", "0.02", res.status, data);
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

  async function loadTrendingSeo() {
    const res = await fetch(`/api/seo/trending?lang=${encodeURIComponent(currentLang)}`);
    const data = await res.json();
    $("seo-count-pill").textContent = `${data.total_indexed_seo_pages || 153} SEO Pages Indexed`;
    const grid = $("trending-seo-box");
    grid.innerHTML = "";
    const tokens = data.tokens || [];
    if (!tokens.length) {
      grid.innerHTML = `<div class="muted">Click "Refresh Trending SEO" to harvest live trending Solana tokens into the 8-language sitemap.</div>`;
      return;
    }
    tokens.slice(0, 8).forEach((t) => {
      const div = document.createElement("div");
      div.className = "signal-row";
      const postText = `🔎 $${t.symbol} Solana Pre-Trade Check (TVL $${Number(t.tvl_usd || 0).toLocaleString()}): Token-2022 & Whale Safety Report + Jupiter Safe Swap 👉 ${t.seo_url}`;
      div.innerHTML = `
        <div class="card-head" style="margin-bottom:6px">
          <strong>${t.symbol} (${t.name})</strong>
          <span class="chip">TVL $${Number(t.tvl_usd || 0).toLocaleString()}</span>
        </div>
        <div class="row">
          <a class="btn secondary small" href="${t.seo_url}" target="_blank">Open SEO Page</a>
          <button class="btn accent small">📋 Copy X Reply</button>
        </div>
      `;
      div.querySelector("button").onclick = async (ev) => {
        await navigator.clipboard.writeText(postText);
        ev.target.textContent = "✅ Copied!";
        setTimeout(() => { ev.target.textContent = "📋 Copy X Reply"; }, 1800);
      };
      grid.appendChild(div);
    });
  }

  async function handleBuyPlan(plan) {
    $("purchase-plan").value = plan;
    const info = $("checkout-info");
    if (getPhantom()) {
      try {
        const sig = await payUsdcWithPhantom(plan, info);
        if (sig) {
          $("purchase-tx-sig").value = sig;
          for (let i = 0; i < 8; i++) {
            const ok = await verifyPurchase(true);
            if (ok) return;
            await new Promise((r) => setTimeout(r, 2000));
          }
        }
      } catch (err) {
        info.textContent = `Phantom checkout cancelled/error: ${err.message}`;
      }
    }
    const res = await fetch("/api/pay/build-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    });
    const data = await res.json();
    info.innerHTML = `Send <strong>${data.amount_usdc} USDC</strong> to <code>${data.recipient}</code><br/>Solana Pay URI: <code>${data.solana_pay_uri}</code>`;
  }

  async function verifyPurchase(silent = false) {
    const plan = $("purchase-plan").value;
    const tx_signature = ($("purchase-tx-sig").value || "").trim();
    if (!tx_signature) return false;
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
      return true;
    }
    return false;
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

  $("btn-connect-wallet").onclick = connectPhantom;
  $("btn-scan").onclick = runQuickAudit;
  $("btn-unlock-dossier").onclick = unlockDossier;
  $("btn-build-credits").onclick = () => handleBuyPlan("credit_pack");
  $("btn-build-pro").onclick = () => handleBuyPlan("pro_monthly");
  $("btn-verify-purchase").onclick = () => verifyPurchase(false);

  $("btn-harvest-seo").onclick = async () => {
    $("seo-count-pill").textContent = "Harvesting...";
    await fetch("/api/seo/harvest", { method: "POST" });
    await loadTrendingSeo();
  };

  $("btn-polyquant-live").onclick = async () => {
    const url = `/api/pro/polyquant-live?lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    renderPaidOr402($("polyquant-box"), "PolyQuant Live Signals (>15s Shield)", url, "x402_polyquant", "0.05", res.status, await res.json());
  };
  $("btn-rwa-live").onclick = async () => {
    const url = `/api/pro/rwa-arb?lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    renderPaidOr402($("rwa-box"), "24/7 Solana RWA Parity Arbitrage", url, "x402_alpha", "0.03", res.status, await res.json());
  };
  $("btn-clmm-run").onclick = async () => {
    const tok = ($("clmm-token").value || "SOL").trim();
    const cap = Number($("clmm-cap").value || 2000);
    const url = `/api/pro/clmm-range?token=${encodeURIComponent(tok)}&capital_usd=${cap}&lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    renderPaidOr402($("clmm-box"), `CLMM 7-Width Frontier (${tok})`, url, "x402_alpha", "0.03", res.status, await res.json());
  };
  $("btn-check-key").onclick = async () => {
    const res = await fetch("/api/keys/status", { headers: authHeaders() });
    const data = await res.json();
    $("key-status-badge").textContent = res.ok ? `${data.plan}: ${data.credits_remaining} credits` : "Invalid Key";
  };

  if (params.get("token")) $("token-input").value = params.get("token");

  loadI18n(currentLang).then(() => {
    loadHealth();
    runQuickAudit();
    loadAlphaPreviews();
    loadTrendingSeo();
  });
})();
