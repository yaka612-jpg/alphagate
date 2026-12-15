(() => {
  const SUPPORTED = ["en", "zh-TW", "zh-CN", "vi", "ko", "es", "pt-BR", "ru"];
  const pathSeg = window.location.pathname.replace(/^\/+|\/+$/g, "");
  const params = new URLSearchParams(window.location.search);
  let currentLang = SUPPORTED.includes(params.get("lang"))
    ? params.get("lang")
    : (SUPPORTED.includes(pathSeg) ? pathSeg : "en");
  let uiStrings = null;
  let walletPubkey = "";
  let activeTokenMint = "";
  let spotlightList = [];
  let cachedSolPrice = 195.0;
  let currentMode = (window.location.hash === "#pro" || window.location.hash === "#keys")
    ? "pro"
    : (localStorage.getItem("alphagate_mode") || "simple");

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtUsd(n) {
    const num = Number(n || 0);
    if (num >= 1_000_000) return `$${(num / 1_000_000).toFixed(2)}M`;
    if (num >= 1_000) return `$${(num / 1_000).toFixed(1)}K`;
    return `$${num.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  }

  function fmtPrice(n) {
    const num = Number(n || 0);
    if (num === 0) return "$0";
    if (num < 0.001) return `$${num.toFixed(7)}`;
    if (num < 1) return `$${num.toFixed(4)}`;
    return `$${num.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  }

  function setMode(mode) {
    currentMode = mode === "pro" ? "pro" : "simple";
    localStorage.setItem("alphagate_mode", currentMode);
    $("view-simple").classList.toggle("hidden", currentMode !== "simple");
    $("view-pro").classList.toggle("hidden", currentMode !== "pro");
    $("mode-simple-btn").classList.toggle("active", currentMode === "simple");
    $("mode-pro-btn").classList.toggle("active", currentMode === "pro");
  }

  function getPhantom() {
    const p = window.phantom?.solana || window.solana;
    return p && p.isPhantom ? p : null;
  }

  async function connectPhantom() {
    const provider = getPhantom();
    if (!provider) {
      alert("Phantom wallet not detected. Install Phantom extension or paste a Solana USDC transaction signature.");
      return null;
    }
    const resp = await provider.connect();
    walletPubkey = resp.publicKey.toString();
    $("btn-connect-wallet").textContent = `👻 ${walletPubkey.slice(0, 4)}...${walletPubkey.slice(-4)}`;
    return { provider, pubkey: walletPubkey };
  }

  async function payWithPhantom(plan, currency, statusEl) {
    const cur = (currency || "SOL").toUpperCase();
    const conn = await connectPhantom();
    if (!conn) return null;
    if (statusEl) statusEl.textContent = `Building Solana ${cur} transaction...`;
    const txRes = await fetch("/api/pay/build-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, currency: cur, payer: conn.pubkey }),
    });
    const txData = await txRes.json();
    if (!txData.transaction) {
      if (statusEl) {
        const amtText = cur === "SOL"
          ? `${esc(txData.amount_sol)} SOL (~$${esc(txData.amount_usdc)})`
          : `${esc(txData.amount_usdc)} USDC`;
        statusEl.innerHTML = `Send <strong>${amtText}</strong> to <code>${esc(txData.recipient)}</code>`;
      }
      return null;
    }
    const approveAmt = cur === "SOL"
      ? `${txData.amount_sol} SOL (~$${txData.amount_usdc})`
      : `${txData.amount_usdc} USDC`;
    if (statusEl) statusEl.textContent = `Please approve ${approveAmt} in Phantom...`;
    const { Transaction } = await import("https://esm.sh/@solana/web3.js@1.95.8");
    const rawBytes = Uint8Array.from(atob(txData.transaction), (c) => c.charCodeAt(0));
    const tx = Transaction.from(rawBytes);
    const signed = await conn.provider.signAndSendTransaction(tx);
    const sig = signed.signature;
    if (statusEl) statusEl.textContent = `Submitted (${sig.slice(0, 10)}...). Confirming on Solana...`;
    return sig;
  }

  function authHeaders(extraSig = "") {
    const k = ($("active-api-key")?.value || "").trim();
    const h = { "X-AlphaGate-Lang": currentLang };
    if (k) h["Authorization"] = `Bearer ${k}`;
    if (extraSig) h["X-Payment-Signature"] = extraSig;
    return h;
  }

  // Friendly inline payment prompt (supports direct Native SOL or USDC via Phantom)
  function renderFriendlyPaywall(container, title, url, plan, priceUsdc, data, onUnlocked) {
    const uid = `pay-${Math.random().toString(36).slice(2, 8)}`;
    const payTo = data?.accepts?.[0]?.payTo || "";
    const solAccept = (data?.accepts || []).find((a) => a?.extra?.symbol === "SOL");
    const solAmt = solAccept?.extra?.priceSol
      ? Number(solAccept.extra.priceSol).toFixed(4)
      : (Number(priceUsdc || 1) / Math.max(20, cachedSolPrice)).toFixed(4);
    container.classList.remove("hidden");
    container.innerHTML = `
      <div class="pay-box">
        <div class="card-head" style="margin-bottom:8px">
          <strong>⚡ ${esc(title)}</strong>
          <span class="chip warn">${esc(priceUsdc)} USDC / ~${esc(solAmt)} SOL</span>
        </div>
        <p class="muted" style="margin:0 0 12px">One-time micro-payment — pay directly in native <strong>SOL</strong> or <strong>USDC</strong>, unlocks instantly without subscription.</p>
        <div class="row">
          <button class="btn primary" id="${uid}-phantom-sol" type="button">⚡ Phantom 直接俾 ~${esc(solAmt)} SOL 解鎖</button>
          <button class="btn accent" id="${uid}-phantom-usdc" type="button">💵 Phantom 俾 ${esc(priceUsdc)} USDC 解鎖</button>
        </div>
        <div id="${uid}-status" class="muted mt-12"></div>
        <details>
          <summary>已轉帳（SOL 或 USDC 均可）或使用其他銀包？貼上交易編號 / 查看 x402 開發者帳單</summary>
          <p class="muted" style="margin:8px 0">收款地址 (直接轉 SOL 或 Solana USDC 均可): <code>${esc(payTo)}</code></p>
          <div class="row">
            <input id="${uid}-sig" type="text" placeholder="Paste Solana SOL or USDC tx signature..." />
            <button class="btn accent small" id="${uid}-verify" type="button">Verify &amp; Unlock</button>
          </div>
          <pre class="codebox">${esc(JSON.stringify(data, null, 2))}</pre>
        </details>
      </div>
    `;

    const tryUnlock = async (sig) => {
      const st = $(`${uid}-status`);
      for (let i = 0; i < 8; i++) {
        const r = await fetch(url, { headers: authHeaders(sig) });
        const j = await r.json();
        if (r.status === 200) {
          onUnlocked(j);
          loadHealth();
          return;
        }
        if (st) st.textContent = `Confirming on Solana (${i + 1}/8): ${j.error || "waiting..."}`;
        await new Promise((ok) => setTimeout(ok, 2000));
      }
    };

    $(`${uid}-phantom-sol`).onclick = async () => {
      try {
        const sig = await payWithPhantom(plan, "SOL", $(`${uid}-status`));
        if (sig) await tryUnlock(sig);
      } catch (err) {
        $(`${uid}-status`).textContent = `Phantom: ${err.message}`;
      }
    };
    $(`${uid}-phantom-usdc`).onclick = async () => {
      try {
        const sig = await payWithPhantom(plan, "USDC", $(`${uid}-status`));
        if (sig) await tryUnlock(sig);
      } catch (err) {
        $(`${uid}-status`).textContent = `Phantom: ${err.message}`;
      }
    };
    $(`${uid}-verify`).onclick = async () => {
      const sig = ($(`${uid}-sig`).value || "").trim();
      if (sig) await tryUnlock(sig);
    };
  }

  // Clean visual dossier card (no intimidating raw JSON wall!)
  function renderUnlockedDossier(container, d) {
    const cls = (d.swap_guard || "WARN").toLowerCase();
    const mintStatus = d.mint_authority ? "⚠️ Active" : "✅ Revoked";
    const freezeStatus = d.freeze_authority ? "⚠️ Active" : "✅ Revoked";
    const washStatus = d.wash_trade_flag ? "⚠️ Suspicious" : "✅ Clean";
    const extList = (d.extensions && d.extensions.length) ? d.extensions.join(", ") : "None";
    const flagsHtml = (d.localized_flags && d.localized_flags.length)
      ? `<ul class="clean-list">${d.localized_flags.map((f) => `<li>⚠️ ${esc(f)}</li>`).join("")}</ul>`
      : `<p style="color:var(--primary);font-weight:700">✅ No critical Token-2022 or liquidity trap flags detected.</p>`;

    container.classList.remove("hidden");
    container.innerHTML = `
      <div class="card-head">
        <h3>🔓 ${esc(d.symbol)} Full Security Dossier</h3>
        <span class="chip ${cls}">${esc(d.swap_guard)} · ${esc(d.safety_score)}/100</span>
      </div>
      <p>${esc(d.localized_summary)}</p>
      <div class="check-grid">
        <div class="check-item"><small>Token Program</small><strong>${esc(d.token_program || "spl-token")}</strong></div>
        <div class="check-item"><small>Mint Authority</small><strong>${mintStatus}</strong></div>
        <div class="check-item"><small>Freeze Authority</small><strong>${freezeStatus}</strong></div>
        <div class="check-item"><small>Top-10 Whales</small><strong>${esc(d.top10_whales_pct)}%</strong></div>
        <div class="check-item"><small>Wash Volume Check</small><strong>${washStatus}</strong></div>
        <div class="check-item"><small>Est. Exit Slippage</small><strong>${(Number(d.est_exit_slippage_bps || 0) / 100).toFixed(2)}%</strong></div>
      </div>
      <p class="muted">Token-2022 Extensions: <code>${esc(extList)}</code> · SHA-256 Proof: <code>${esc(String(d.attestation_sha256 || "").slice(0, 16))}...</code></p>
      ${flagsHtml}
      ${d.swap_guard !== "BLOCK" ? `<div class="row mt-12"><button class="btn primary" id="btn-dossier-jump-swap" type="button">👻 ${esc((uiStrings?.btn_instant_swap_tpl || "Instant Swap {symbol} with Phantom").replace("{symbol}", d.symbol))}</button></div>` : ""}
      <details><summary>View Raw Attested JSON</summary><pre class="codebox">${esc(JSON.stringify(d, null, 2))}</pre></details>
    `;
    const jumpSwap = $("btn-dossier-jump-swap");
    if (jumpSwap) {
      jumpSwap.onclick = () => {
        const directBtn = $("btn-direct-swap");
        if (directBtn) {
          directBtn.scrollIntoView({ behavior: "smooth", block: "center" });
          directBtn.click();
        }
      };
    }
  }

  function renderPqCardHtml(item) {
    const roiPill = item.roi_pct
      ? `<span class="pq-roi-badge">${esc(item.roi_pct)} ROI</span>`
      : `<span class="chip">${esc(item.price_flow)}</span>`;
    const pickHtml = item.pick ? `<span class="pq-pick">🎯 ${esc(item.pick)}</span>` : "";
    return `
      <div class="pq-card">
        <div class="pq-top">
          <span class="chip allow">${esc(item.strategy_label || item.strategy)}</span>
          <div style="display:flex;align-items:center;gap:6px">
            ${roiPill}
            <span class="muted" style="font-size:0.76rem">${esc(item.time_bucket || "")}</span>
          </div>
        </div>
        <div class="pq-market">${esc(item.market || item.localized_headline)}</div>
        <div class="pq-meta">
          ${pickHtml}
          <span>${esc(item.price_flow)}</span>
        </div>
        <div class="muted" style="font-size:0.83rem">${esc(item.thesis || "")}</div>
      </div>
    `;
  }

  function renderUnlockedPolyquant(container, data) {
    const rows = (data.live_signals || []).map(renderPqCardHtml).join("");
    container.classList.remove("hidden");
    container.innerHTML = `
      <div class="card-head" style="margin-bottom:10px">
        <strong>🔓 Live Whale &amp; Weather Feed</strong>
        <span class="chip allow">${esc(data.live_signals_count)} Signals</span>
      </div>
      ${rows || '<div class="muted">No active signals right now.</div>'}
      <details><summary>View Raw JSON</summary><pre class="codebox">${esc(JSON.stringify(data, null, 2))}</pre></details>
    `;
  }

  function renderUnlockedRwa(container, data) {
    const rows = (data.assets || [])
      .map((a) => `<tr><td><strong>${esc(a.symbol)}</strong></td><td>${fmtPrice(a.dex_price_usd)} / ${fmtPrice(a.wall_street_ref_usd)}</td><td>${esc(a.spread_bps)} bps</td><td><span class="chip">${esc(a.signal)}</span></td></tr>`)
      .join("");
    container.classList.remove("hidden");
    container.innerHTML = `
      <table><thead><tr><th>Asset</th><th>DEX / Spot</th><th>Spread</th><th>Signal</th></tr></thead><tbody>${rows}</tbody></table>
      <details><summary>View Raw JSON</summary><pre class="codebox">${esc(JSON.stringify(data, null, 2))}</pre></details>
    `;
  }

  function renderUnlockedClmm(container, data) {
    const best = data.optimal_range?.range_label || "";
    const rows = (data.frontier || [])
      .map((f) => {
        const isBest = f.range_label === best;
        return `<tr class="${isBest ? "highlight-row" : ""}">
          <td><strong>${esc(f.range_label)}</strong> ${isBest ? '<span class="chip allow">⭐ Optimal</span>' : ""}</td>
          <td>${esc(f.survival_7d_pct)}%</td>
          <td>${esc(f.fee_boost_x)}x</td>
          <td>$${esc(f.est_7d_fee_usd)}</td>
          <td>-$${esc(f.est_7d_il_usd)}</td>
          <td><strong>$${esc(f.est_7d_net_usd)}</strong></td>
        </tr>`;
      })
      .join("");
    container.innerHTML = `
      <p class="muted" style="margin-top:0">${esc(data.symbol)} · Capital: $${esc(data.capital_usd)} · Ann. Vol: ${esc(data.annualized_vol_pct)}%</p>
      <table><thead><tr><th>Range Width</th><th>7d Survival</th><th>Fee Boost</th><th>Est. 7d Fee</th><th>Est. 7d IL</th><th>Est. 7d Net</th></tr></thead><tbody>${rows}</tbody></table>
      <details><summary>View Raw JSON</summary><pre class="codebox">${esc(JSON.stringify(data, null, 2))}</pre></details>
    `;
  }

  async function loadHealth() {
    const res = await fetch("/api/health");
    const data = await res.json();
    if (!data.live_wallet_configured) $("wallet-warn").classList.remove("hidden");
    renderSeoAndMcp(data);
  }

  function renderSpotlightChips(tokens, activeMint = "") {
    const chips = $("quick-chips");
    chips.innerHTML = "";
    (tokens || []).forEach((tok) => {
      const btn = document.createElement("span");
      btn.className = "chip btn-chip" + (activeMint && tok.mint === activeMint ? " active-chip" : "");
      const volTag = Number(tok.volume_24h_usd || 0) >= 1000 ? ` · ${fmtUsd(tok.volume_24h_usd)}` : "";
      btn.textContent = `${tok.is_new_pool ? "🔥 " : ""}${tok.symbol}${volTag}`;
      btn.title = `${tok.name || tok.symbol} (${tok.mint})`;
      btn.onclick = () => {
        $("token-input").value = tok.symbol;
        activeTokenMint = tok.mint;
        renderSpotlightChips(spotlightList, tok.mint);
        runQuickAudit(tok.mint, false);
      };
      chips.appendChild(btn);
    });
  }

  async function loadI18n(lang) {
    currentLang = lang;
    const res = await fetch(`/api/i18n?lang=${encodeURIComponent(lang)}`);
    uiStrings = await res.json();

    $("mode-simple-btn").textContent = uiStrings.mode_simple || "🌱 Simple";
    $("mode-pro-btn").textContent = uiStrings.mode_pro || "⚙️ Pro / API";
    if (!walletPubkey) $("btn-connect-wallet").textContent = uiStrings.connect_wallet || "👻 Connect Phantom";
    $("simple-hero-title").textContent = uiStrings.simple_hero_title || uiStrings.hero_title;
    $("simple-hero-sub").textContent = uiStrings.simple_hero_sub || uiStrings.hero_sub;
    $("token-input").placeholder = uiStrings.search_placeholder || "Paste any new Solana coin mint address...";
    if ($("hot-coins-label")) $("hot-coins-label").textContent = uiStrings.hot_new_coins_label || "🔥 Live New & Trending Coins (1-Click Check):";
    $("btn-scan").textContent = `🔍 ${uiStrings.cta_scan}`;
    $("whales-card-title").textContent = uiStrings.whales_card_title;
    $("whales-private-note").textContent = uiStrings.whales_private_note || "";
    $("rwa-card-title").textContent = uiStrings.rwa_card_title;
    $("brand-tagline").textContent = uiStrings.brand_tagline;
    $("tab-btn-keys").textContent = uiStrings.tab_keys;
    $("tab-btn-growth").textContent = uiStrings.tab_growth;
    $("btn-build-credits").textContent = `⚡ ${uiStrings.cta_buy_credits}`;
    $("btn-build-pro").textContent = `⚡ ${uiStrings.cta_buy_pro}`;

    const sel = $("lang-select");
    sel.innerHTML = "";
    (uiStrings.languages || []).forEach((item) => {
      const opt = document.createElement("option");
      opt.value = item.code;
      opt.textContent = `${item.flag} ${item.native}`;
      if (item.code === currentLang) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  async function runQuickAudit(explicitQuery = "", isAuto = false) {
    const typed = ($("token-input").value || "").trim();
    const token = (explicitQuery || activeTokenMint || typed).trim();
    const box = $("guard-result");
    $("dossier-result").classList.add("hidden");
    box.classList.remove("hidden");
    box.innerHTML = `<div class="muted">🔍 Checking ${esc(token || "trending Solana coin")} on Solana...</div>`;

    const autoQs = isAuto ? "&auto=1" : "";
    const tokQs = token ? `token=${encodeURIComponent(token)}&` : "";
    const res = await fetch(`/api/free/quick-audit?${tokQs}lang=${encodeURIComponent(currentLang)}${autoQs}`);
    const data = await res.json();
    if (!res.ok) {
      box.innerHTML = `<div class="chip block">${esc(data.error || "Error")}</div>`;
      return;
    }
    if (data.mint) {
      activeTokenMint = data.mint;
      if (!$("token-input").value.trim()) $("token-input").value = data.symbol || data.mint;
      renderSpotlightChips(spotlightList, data.mint);
    }

    const guard = data.swap_guard || "WARN";
    const cls = guard.toLowerCase();
    const verdictText = uiStrings?.verdict?.[guard] || guard;
    const swap = data.monetized_swap || {};
    const bullets = (uiStrings?.deep_box_bullets || [])
      .map((b) => `<li>✓ ${esc(b)}</li>`)
      .join("");

    const defaultPayCur = String(data.symbol || "").toUpperCase() === "SOL" ? "USDC" : "SOL";
    const defaultAmt = defaultPayCur === "SOL" ? "0.1" : "100";
    const defaultSlip = Number(data.tvl_usd || 0) < 200000 ? 250 : 100;
    const directTitle = (uiStrings?.direct_swap_title_tpl || "⚡ Direct Swap {symbol}").replace("{symbol}", data.symbol);
    const instantBtnLbl = (uiStrings?.btn_instant_swap_tpl || "👻 Instant Swap {symbol} with Phantom").replace("{symbol}", data.symbol);
    const solLabel = uiStrings?.pay_with_sol || "◎ Pay SOL";
    const usdcLabel = uiStrings?.pay_with_usdc || "💵 Pay USDC";
    const slipLabel = uiStrings?.slippage_lbl || "Slippage";
    const jupFallbackLbl = uiStrings?.open_jup_fallback || "↗ Or open on Jupiter";

    const swapActionHtml = swap.enabled
      ? `
        <div class="sub-card">
          <h4>${esc(directTitle)}</h4>
          <div class="swap-toggle-row">
            <div class="swap-pills" id="swap-cur-pills">
              <button class="mini-pill${defaultPayCur === "SOL" ? " active" : ""}" data-cur="SOL" type="button">${esc(solLabel)}</button>
              <button class="mini-pill${defaultPayCur === "USDC" ? " active" : ""}" data-cur="USDC" type="button">${esc(usdcLabel)}</button>
            </div>
            <div class="swap-pills" id="swap-slip-pills" title="${esc(slipLabel)}">
              <button class="mini-pill${defaultSlip === 50 ? " active" : ""}" data-slip="50" type="button">0.5%</button>
              <button class="mini-pill${defaultSlip === 100 ? " active" : ""}" data-slip="100" type="button">1%</button>
              <button class="mini-pill${defaultSlip === 250 ? " active" : ""}" data-slip="250" type="button">2.5%</button>
            </div>
          </div>
          <div class="row" style="margin-bottom:8px">
            <input id="swap-amt-input" type="number" value="${defaultAmt}" min="0.01" step="any" style="max-width:140px;font-weight:700" />
            <span id="swap-cur-badge" class="chip">${defaultPayCur}</span>
            <div class="swap-pills" id="swap-preset-pills"></div>
          </div>
          <div id="swap-live-preview" class="swap-est-box">⏳ Calculating live Jupiter route...</div>
          <button class="btn primary full" id="btn-direct-swap" type="button">${esc(instantBtnLbl)}</button>
          <div id="swap-status-box" class="muted mt-12 hidden"></div>
          <div class="swap-fallback-row">
            <span>Jupiter Protected Router</span>
            <a id="swap-jup-link" href="${esc(swap.jupiter_web_url || "https://jup.ag")}" target="_blank" rel="noopener">${esc(jupFallbackLbl)}</a>
          </div>
        </div>
      `
      : `
        <div class="sub-card" style="border-color:rgba(239,68,68,0.5)">
          <h4 style="color:var(--danger)">🚨 ${esc(verdictText)}</h4>
          <p class="muted" style="margin:0">${esc(uiStrings?.block_no_swap || "Swap disabled due to high risk.")}</p>
        </div>
      `;

    box.innerHTML = `
      <div class="verdict-banner ${cls}">
        <div>
          <span class="chip ${cls}">${esc(verdictText)}</span>
          <h2 style="margin:6px 0 2px">${esc(data.symbol)} <span class="muted" style="font-size:0.95rem;font-weight:500">(${esc(data.name)})</span></h2>
        </div>
        <div style="text-align:right">
          <div class="score-big">${esc(data.safety_score)}<span style="font-size:1rem;color:var(--muted)"> / 100</span></div>
        </div>
      </div>

      <div class="metrics-3">
        <div class="metric-box"><small>${esc(uiStrings?.lbl_price || "Price")}</small><strong>${fmtPrice(data.price_usd)}</strong></div>
        <div class="metric-box"><small>${esc(uiStrings?.lbl_liquidity || "Liquidity")}</small><strong>${fmtUsd(data.tvl_usd)}</strong></div>
        <div class="metric-box"><small>${esc(uiStrings?.lbl_verdict || "Verdict")}</small><strong>${esc(verdictText)}</strong></div>
      </div>

      <p style="margin:0 0 16px">${esc(data.localized_summary)}</p>

      <div class="grid-2">
        ${swapActionHtml}
        <div class="sub-card">
          <h4>${esc(uiStrings?.deep_box_title || "Deep Audit (1 USDC / SOL)")}</h4>
          <ul class="clean-list">${bullets}</ul>
          <button class="btn accent full" id="btn-unlock-dossier-inline" type="button">🔓 ${esc(uiStrings?.cta_unlock_x402 || "Unlock Full Dossier (1 USDC / SOL)")}</button>
        </div>
      </div>
    `;

    $("btn-unlock-dossier-inline").onclick = unlockDossier;

    const directSwapBtn = $("btn-direct-swap");
    if (directSwapBtn) {
      let swapCur = defaultPayCur;
      let swapSlip = defaultSlip;
      let quoteTimer = null;

      const renderPresets = () => {
        const wrap = $("swap-preset-pills");
        if (!wrap) return;
        const vals = swapCur === "SOL" ? ["0.05", "0.1", "0.5", "1"] : ["25", "100", "250", "500"];
        wrap.innerHTML = "";
        vals.forEach((v) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "mini-pill";
          b.textContent = swapCur === "SOL" ? `${v} SOL` : `$${v}`;
          b.onclick = () => {
            $("swap-amt-input").value = v;
            refreshLiveQuote();
          };
          wrap.appendChild(b);
        });
      };

      const refreshLiveQuote = async () => {
        const previewEl = $("swap-live-preview");
        const amt = Number($("swap-amt-input")?.value || 0);
        if (!previewEl || !(amt > 0)) return;
        previewEl.textContent = "⏳ Fetching live Jupiter quote...";
        try {
          const qUrl = `/api/swap/quote?output_token=${encodeURIComponent(data.mint)}&input_token=${encodeURIComponent(swapCur)}&amount=${encodeURIComponent(amt)}&slippage_bps=${swapSlip}&lang=${encodeURIComponent(currentLang)}`;
          const qRes = await fetch(qUrl);
          const qData = await qRes.json();
          if (!qRes.ok) {
            previewEl.textContent = `⚠️ ${qData.error || "Quote unavailable"}`;
            return;
          }
          const sw = qData.swap || {};
          const routeStr = (sw.route_labels || ["Jupiter"]).slice(0, 2).join(" → ");
          const estLbl = uiStrings?.est_receive_lbl || "Est. Receive";
          const estOut = Number(sw.est_output_tokens || 0);
          const estText = estOut > 0
            ? `${estOut.toLocaleString(undefined, { maximumFractionDigits: estOut >= 10 ? 2 : 5 })} ${esc(data.symbol)}`
            : esc(data.symbol);
          previewEl.innerHTML = `<strong>${esc(estLbl)}:</strong> ≈ ${estText} <span class="muted">(~${fmtUsd(sw.amount_usd)})</span><br/><span class="muted">Route: ${esc(routeStr)} · Impact: ${esc(sw.price_impact_pct)}%</span>`;
          if (sw.jupiter_web_url && $("swap-jup-link")) $("swap-jup-link").href = sw.jupiter_web_url;
        } catch (_err) {
          previewEl.textContent = "⚠️ Live quote temporarily unavailable — try Jupiter link below.";
        }
      };

      $("swap-cur-pills").querySelectorAll("button").forEach((btn) => {
        btn.onclick = () => {
          swapCur = btn.dataset.cur;
          $("swap-cur-pills").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === btn));
          $("swap-cur-badge").textContent = swapCur;
          $("swap-amt-input").value = swapCur === "SOL" ? "0.1" : "100";
          renderPresets();
          refreshLiveQuote();
        };
      });

      $("swap-slip-pills").querySelectorAll("button").forEach((btn) => {
        btn.onclick = () => {
          swapSlip = Number(btn.dataset.slip || 100);
          $("swap-slip-pills").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === btn));
          refreshLiveQuote();
        };
      });

      $("swap-amt-input").addEventListener("input", () => {
        if (quoteTimer) clearTimeout(quoteTimer);
        quoteTimer = setTimeout(refreshLiveQuote, 320);
      });

      renderPresets();
      refreshLiveQuote();

      directSwapBtn.onclick = async () => {
        const amt = Number($("swap-amt-input")?.value || 0);
        const stBox = $("swap-status-box");
        stBox.classList.remove("hidden");
        if (!(amt > 0)) {
          stBox.textContent = "Please enter a valid swap amount.";
          return;
        }
        const provider = getPhantom();
        if (!provider) {
          const jupHref = $("swap-jup-link")?.href || swap.jupiter_web_url || "https://jup.ag";
          stBox.innerHTML = `Phantom extension not detected in this browser. <a href="${esc(jupHref)}" target="_blank" rel="noopener"><strong>↗ Open pre-filled swap on Jupiter</strong></a>`;
          return;
        }
        try {
          stBox.textContent = "👻 Connecting Phantom wallet...";
          const conn = await connectPhantom();
          if (!conn) return;
          stBox.textContent = `⚡ Building live Jupiter ${swapCur} → ${data.symbol} transaction...`;
          const sRes = await fetch("/api/swap/build", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              input_token: swapCur,
              output_token: data.mint,
              input_amount: amt,
              slippage_bps: swapSlip,
              user_public_key: conn.pubkey,
              lang: currentLang,
            }),
          });
          const sData = await sRes.json();
          if (!sRes.ok) {
            stBox.textContent = `🚨 ${sData.error || "Swap blocked or failed."}`;
            return;
          }
          const sw = sData.swap || {};
          if (!sw.swap_transaction_b64) {
            stBox.innerHTML = `Route unavailable for direct signing right now. <a href="${esc(sw.jupiter_web_url || "https://jup.ag")}" target="_blank" rel="noopener"><strong>↗ Complete on Jupiter</strong></a>`;
            return;
          }
          stBox.textContent = `👻 Please approve ${amt} ${swapCur} → ${data.symbol} in Phantom...`;
          const { VersionedTransaction } = await import("https://esm.sh/@solana/web3.js@1.95.8");
          const rawBytes = Uint8Array.from(atob(sw.swap_transaction_b64), (c) => c.charCodeAt(0));
          const signed = await conn.provider.signAndSendTransaction(VersionedTransaction.deserialize(rawBytes));
          const txSig = signed?.signature || "";
          const solscanUrl = `https://solscan.io/tx/${encodeURIComponent(txSig)}`;
          stBox.innerHTML = `✅ <strong>Swap submitted on Solana!</strong> <a href="${solscanUrl}" target="_blank" rel="noopener">↗ View on Solscan (${esc(txSig.slice(0, 10))}...)</a>`;
          if (txSig) {
            fetch("/api/swap/submitted", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                tx_signature: txSig,
                input_symbol: sw.input_symbol || swapCur,
                input_amount: sw.input_amount || amt,
                output_symbol: sw.output_symbol || data.symbol,
                amount_usd: sw.amount_usd || 0,
                wallet: conn.pubkey,
                lang: currentLang,
              }),
            }).catch(() => {});
          }
        } catch (err) {
          stBox.textContent = `Phantom: ${err?.message || err}`;
        }
      };
    }
  }

  async function unlockDossier() {
    const token = (activeTokenMint || $("token-input").value || "").trim();
    const displaySym = ($("token-input").value || token || "Token").trim();
    const box = $("dossier-result");
    const url = `/api/pro/dossier?token=${encodeURIComponent(token)}&lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    const data = await res.json();
    if (res.status === 200) {
      renderUnlockedDossier(box, data);
    } else {
      const priceU = data?.accepts?.[0]?.extra?.priceUsdc ?? "1.0";
      renderFriendlyPaywall(box, `${displaySym} Full Trap Dossier`, url, "x402_dossier", String(priceU), data, (okData) => renderUnlockedDossier(box, okData));
    }
  }

  async function loadAlphaPreviews() {
    const [pqRes, rwaRes] = await Promise.all([
      fetch(`/api/free/polyquant-proof?lang=${encodeURIComponent(currentLang)}`),
      fetch(`/api/free/rwa-preview?lang=${encodeURIComponent(currentLang)}`),
    ]);
    const pq = await pqRes.json();
    const rwa = await rwaRes.json();

    const winsHtml = (pq.verified_profit_locks || []).slice(0, 3)
      .map(renderPqCardHtml)
      .join("");
    $("simple-polyquant-box").innerHTML = winsHtml || `<div class="muted">No closed profit-locks yet.</div>`;

    const rwaList = rwa.assets || rwa.visible_assets || [];
    const rwaRows = rwaList
      .map((a) => `
        <tr>
          <td><strong>${esc(a.symbol)}</strong></td>
          <td>${fmtPrice(a.dex_price_usd)} <span class="muted">/ ${fmtPrice(a.wall_street_ref_usd)}</span></td>
          <td><span class="chip">${esc(a.spread_bps)} bps</span></td>
          <td><button class="btn secondary small rwa-swap-pick" data-sym="${esc(a.symbol)}" type="button">⚡ Swap</button></td>
        </tr>
      `)
      .join("");
    $("simple-rwa-box").innerHTML = `<table><thead><tr><th>Stock</th><th>DEX / Spot</th><th>Spread</th><th></th></tr></thead><tbody>${rwaRows}</tbody></table>`;
    $("simple-rwa-box").querySelectorAll(".rwa-swap-pick").forEach((btn) => {
      btn.onclick = () => {
        $("token-input").value = btn.dataset.sym;
        activeTokenMint = "";
        runQuickAudit(btn.dataset.sym, false);
        window.scrollTo({ top: 0, behavior: "smooth" });
      };
    });
  }

  function renderSeoAndMcp(health) {
    const seoEl = $("seo-links");
    seoEl.innerHTML = "";
    [["ko", "BONK"], ["vi", "NVDAx"], ["zh-TW", "SOL"], ["pt-BR", "WIF"], ["es", "TSLAx"], ["ru", "JUP"]].forEach(([l, s]) => {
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
    }, null, 2);
  }

  async function loadTrendingSeo() {
    const res = await fetch(`/api/seo/trending?lang=${encodeURIComponent(currentLang)}`);
    const data = await res.json();
    if (data.sol_price_usd) cachedSolPrice = Number(data.sol_price_usd);
    spotlightList = data.spotlight_tokens || [];
    renderSpotlightChips(spotlightList, activeTokenMint);
    $("seo-count-pill").textContent = `${data.total_indexed_seo_pages || 153} SEO Pages`;
    const grid = $("trending-seo-box");
    grid.innerHTML = "";
    (data.tokens || []).slice(0, 8).forEach((t) => {
      const div = document.createElement("div");
      div.className = "signal-row";
      const postText = `🔎 $${t.symbol} Solana Pre-Trade Check (TVL ${fmtUsd(t.tvl_usd)}): Token-2022 & Whale Safety Report + Jupiter Safe Swap 👉 ${t.seo_url}`;
      div.innerHTML = `
        <div class="card-head" style="margin-bottom:6px"><strong>${esc(t.symbol)} (${esc(t.name)})</strong><span class="chip">${fmtUsd(t.tvl_usd)}</span></div>
        <div class="row"><a class="btn secondary small" href="${esc(t.seo_url)}" target="_blank">Open SEO</a><button class="btn accent small" type="button">📋 Copy X Reply</button></div>
      `;
      div.querySelector("button").onclick = async (ev) => {
        await navigator.clipboard.writeText(postText);
        ev.target.textContent = "✅ Copied!";
        setTimeout(() => { ev.target.textContent = "📋 Copy X Reply"; }, 1800);
      };
      grid.appendChild(div);
    });
    return data;
  }

  async function handleBuyPlan(plan, currency = "USDC") {
    const cur = (currency || "USDC").toUpperCase();
    $("purchase-plan").value = plan;
    const info = $("checkout-info");
    if (getPhantom()) {
      try {
        const sig = await payWithPhantom(plan, cur, info);
        if (sig) {
          $("purchase-tx-sig").value = sig;
          for (let i = 0; i < 8; i++) {
            if (await verifyPurchase()) return;
            await new Promise((r) => setTimeout(r, 2000));
          }
        }
      } catch (err) {
        info.textContent = `Phantom: ${err.message}`;
      }
    }
    const res = await fetch("/api/pay/build-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, currency: cur }),
    });
    const data = await res.json();
    const amtText = cur === "SOL"
      ? `${esc(data.amount_sol)} SOL (~$${esc(data.amount_usdc)})`
      : `${esc(data.amount_usdc)} USDC`;
    info.innerHTML = `Send <strong>${amtText}</strong> to <code>${esc(data.recipient)}</code>`;
  }

  async function verifyPurchase() {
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

  // Event listeners
  $("mode-simple-btn").onclick = () => setMode("simple");
  $("mode-pro-btn").onclick = () => setMode("pro");
  $("lang-select").onchange = (ev) => {
    loadI18n(ev.target.value).then(() => {
      runQuickAudit(activeTokenMint || $("token-input").value, true);
      loadAlphaPreviews();
      loadTrendingSeo();
    });
  };
  $("btn-connect-wallet").onclick = connectPhantom;
  $("token-input").addEventListener("input", () => { activeTokenMint = ""; });
  $("btn-scan").onclick = () => runQuickAudit($("token-input").value, false);
  $("token-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") runQuickAudit($("token-input").value, false);
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`panel-${btn.dataset.tab}`).classList.add("active");
    };
  });

  $("btn-clmm-run").onclick = async () => {
    const tok = ($("clmm-token").value || "SOL").trim();
    const cap = Number($("clmm-cap").value || 2000);
    const box = $("clmm-box");
    const url = `/api/pro/clmm-range?token=${encodeURIComponent(tok)}&capital_usd=${cap}&lang=${encodeURIComponent(currentLang)}`;
    const res = await fetch(url, { headers: authHeaders() });
    const data = await res.json();
    if (res.status === 200) renderUnlockedClmm(box, data);
    else renderFriendlyPaywall(box, `CLMM 7-Width Frontier (${tok})`, url, "x402_alpha", "0.03", data, (ok) => renderUnlockedClmm(box, ok));
  };

  $("btn-build-credits").onclick = () => handleBuyPlan("credit_pack", "USDC");
  if ($("btn-build-credits-sol")) $("btn-build-credits-sol").onclick = () => handleBuyPlan("credit_pack", "SOL");
  $("btn-build-pro").onclick = () => handleBuyPlan("pro_monthly", "USDC");
  if ($("btn-build-pro-sol")) $("btn-build-pro-sol").onclick = () => handleBuyPlan("pro_monthly", "SOL");
  $("btn-verify-purchase").onclick = verifyPurchase;
  $("btn-check-key").onclick = async () => {
    const res = await fetch("/api/keys/status", { headers: authHeaders() });
    const data = await res.json();
    $("key-status-badge").textContent = res.ok ? `${data.plan}: ${data.credits_remaining} credits` : "Invalid Key";
  };
  $("btn-harvest-seo").onclick = async () => {
    $("seo-count-pill").textContent = "Harvesting...";
    await fetch("/api/seo/harvest", { method: "POST" });
    await loadTrendingSeo();
  };

  const urlTok = (params.get("token") || "").trim();
  if (urlTok) $("token-input").value = urlTok;
  setMode(currentMode);

  loadI18n(currentLang).then(async () => {
    loadHealth();
    loadAlphaPreviews();
    const trend = await loadTrendingSeo();
    if (urlTok) {
      runQuickAudit(urlTok, false);
    } else if (trend?.spotlight_tokens?.length) {
      const top = trend.spotlight_tokens[0];
      $("token-input").value = top.symbol;
      activeTokenMint = top.mint;
      renderSpotlightChips(spotlightList, top.mint);
      runQuickAudit(top.mint, true);
    } else {
      runQuickAudit("", true);
    }
  });
})();
