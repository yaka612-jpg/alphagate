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

  function getPhantom() {
    const p = window.phantom?.solana || window.solana;
    return p && p.isPhantom ? p : null;
  }

  async function connectPhantom() {
    const provider = getPhantom();
    if (!provider) return null;
    const resp = await provider.connect();
    walletPubkey = resp.publicKey.toString();
    $("btn-connect-wallet").textContent = `👻 ${walletPubkey.slice(0, 4)}...${walletPubkey.slice(-4)}`;
    return { provider, pubkey: walletPubkey };
  }

  function renderSpotlightChips(tokens, activeMint = "") {
    const chips = $("quick-chips");
    if (!chips) return;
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

    if (!walletPubkey) $("btn-connect-wallet").textContent = uiStrings.connect_wallet || "👻 Connect Phantom";
    $("simple-hero-title").textContent = uiStrings.simple_hero_title || uiStrings.hero_title;
    $("simple-hero-sub").textContent = uiStrings.simple_hero_sub || uiStrings.hero_sub;
    $("token-input").placeholder = uiStrings.search_placeholder || "Paste any new Solana coin mint address...";
    if ($("hot-coins-label")) {
      $("hot-coins-label").textContent = uiStrings.hot_new_coins_label || "🔥 Live New & Trending Coins (1-Click Check):";
    }
    $("btn-scan").textContent = `🔍 ${uiStrings.cta_scan}`;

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

  async function loadTrendingSpotlight() {
    const res = await fetch(`/api/seo/trending?lang=${encodeURIComponent(currentLang)}`);
    const data = await res.json();
    spotlightList = data.spotlight_tokens || [];
    renderSpotlightChips(spotlightList, activeTokenMint);
    return data;
  }

  async function runQuickAudit(explicitQuery = "", isAuto = false) {
    const typed = ($("token-input").value || "").trim();
    const token = (explicitQuery || activeTokenMint || typed).trim();
    const box = $("guard-result");
    box.classList.remove("hidden");
    box.classList.remove("review-host");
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
    const isBlocked = guard === "BLOCK";
    const isNonTransferable = (data.risk_flag_keys || []).includes("non_transferable");

    const mintStatus = data.mint_authority ? (uiStrings?.status_active || "⚠️ Active") : (uiStrings?.status_revoked || "✅ Revoked");
    const freezeStatus = data.freeze_authority ? (uiStrings?.status_active || "⚠️ Active") : (uiStrings?.status_revoked || "✅ Revoked");
    const washStatus = data.wash_trade_flag ? (uiStrings?.status_warn || "⚠️ Suspicious") : (uiStrings?.status_clean || "✅ Clean");
    const slipPct = (Number(data.est_exit_slippage_bps || 0) / 100).toFixed(2);
    const extList = (data.extensions && data.extensions.length) ? data.extensions.join(", ") : "None";
    const flagsHtml = (data.localized_flags && data.localized_flags.length)
      ? `<ul class="clean-list" style="margin-top:10px">${data.localized_flags.map((f) => `<li>⚠️ ${esc(f)}</li>`).join("")}</ul>`
      : `<p style="color:var(--primary);font-weight:700;margin:10px 0 0">${esc(uiStrings?.no_traps_msg || "✅ No critical traps detected.")}</p>`;

    const buyTabLbl = (uiStrings?.tab_buy_tpl || "🟢 Buy {symbol}").replace("{symbol}", data.symbol);
    const sellTabLbl = uiStrings?.tab_sell_tpl || "🏃 Sell / Exit";
    const shareBtnLbl = uiStrings?.btn_share_report || "📋 Copy Safety Card (TG/X)";

    const defaultSide = isBlocked && !isNonTransferable ? "SELL" : "BUY";
    const defaultCur = String(data.symbol || "").toUpperCase() === "SOL" ? "USDC" : "SOL";
    const defaultSlip = Number(data.tvl_usd || 0) < 200000 ? 250 : 100;

    box.classList.add("review-host");
    box.innerHTML = `
      <div class="review-swap-grid">
        <div class="card review-main-card">
          <div class="verdict-banner ${cls}">
            <div>
              <span class="chip ${cls}">${esc(verdictText)}</span>
              <h2 style="margin:6px 0 2px">${esc(data.symbol)} <span class="muted" style="font-size:0.95rem;font-weight:500">(${esc(data.name)})</span></h2>
            </div>
            <div style="text-align:right">
              <div class="score-big">${esc(data.safety_score)}<span style="font-size:1rem;color:var(--muted)"> / 100</span></div>
            </div>
          </div>

          <div class="ext-bar">
            <div class="swap-pills">
              <a class="mini-pill" href="https://dexscreener.com/solana/${encodeURIComponent(data.mint)}" target="_blank" rel="noopener">📊 DexScreener</a>
              <a class="mini-pill" href="https://solscan.io/token/${encodeURIComponent(data.mint)}" target="_blank" rel="noopener">🔎 Solscan</a>
              <button class="mini-pill" id="btn-copy-mint" type="button">📋 ${esc(data.mint.slice(0, 4))}...${esc(data.mint.slice(-4))}</button>
            </div>
            <button class="btn secondary small" id="btn-share-card" type="button">${esc(shareBtnLbl)}</button>
          </div>

          <div class="metrics-3">
            <div class="metric-box"><small>${esc(uiStrings?.lbl_price || "Price")}</small><strong>${fmtPrice(data.price_usd)}</strong></div>
            <div class="metric-box"><small>${esc(uiStrings?.lbl_liquidity || "Liquidity")}</small><strong>${fmtUsd(data.tvl_usd)}</strong></div>
            <div class="metric-box"><small>${esc(uiStrings?.lbl_vol24 || "24h Volume")}</small><strong>${fmtUsd(data.volume_24h_usd)}</strong></div>
          </div>

          <div class="check-grid">
            <div class="check-item"><small>${esc(uiStrings?.chk_program || "Token Program")}</small><strong>${esc(data.token_program || "spl-token")}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_mint_auth || "Mint Authority")}</small><strong>${esc(mintStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_freeze_auth || "Freeze Authority")}</small><strong>${esc(freezeStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_whales || "Top-10 Whales")}</small><strong>${esc(data.top10_whales_pct)}%</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_wash || "Wash Volume")}</small><strong>${esc(washStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_slippage || "Exit Slippage ($5K)")}</small><strong>${esc(slipPct)}%</strong></div>
          </div>

          ${data.is_token_2022 ? `<p class="muted" style="margin:6px 0 0">Token-2022 Extensions: <code>${esc(extList)}</code></p>` : ""}
          ${flagsHtml}
        </div>

        <div class="card swap-side-card" id="swap-side-card">
          <div class="side-tabs">
            <button class="side-tab${defaultSide === "BUY" ? " active-buy" : ""}" id="tab-swap-buy" type="button">${esc(buyTabLbl)}</button>
            <button class="side-tab${defaultSide === "SELL" ? " active-sell" : ""}" id="tab-swap-sell" type="button">${esc(sellTabLbl)}</button>
          </div>
          <div id="swap-side-body"></div>
        </div>
      </div>
    `;

    // 1-Click Copy Mint
    $("btn-copy-mint").onclick = async (ev) => {
      try {
        await navigator.clipboard.writeText(data.mint);
        const orig = ev.target.textContent;
        ev.target.textContent = "✅ Copied";
        setTimeout(() => { ev.target.textContent = orig; }, 1400);
      } catch (_e) {}
    };

    // 1-Click Viral Share Card for TG / X / Discord
    $("btn-share-card").onclick = async (ev) => {
      const emoji = guard === "ALLOW" ? "🟢" : (guard === "WARN" ? "⚠️" : "🚨");
      const shareUrl = `${window.location.origin}/?token=${encodeURIComponent(data.mint)}`;
      const cardText = [
        `${emoji} $${data.symbol} Solana On-Chain Check (${data.safety_score}/100 · ${verdictText})`,
        `• Mint/Freeze: ${mintStatus} / ${freezeStatus} | Top-10 Whales: ${data.top10_whales_pct}%`,
        `• TVL: ${fmtUsd(data.tvl_usd)} | 24h Vol: ${fmtUsd(data.volume_24h_usd)} | Exit Slippage: ${slipPct}%`,
        `👉 Free Check + 1-Click Buy/Sell: ${shareUrl}`,
      ].join("\n");
      try {
        await navigator.clipboard.writeText(cardText);
        ev.target.textContent = uiStrings?.copied_toast || "✅ Copied!";
        setTimeout(() => { ev.target.textContent = shareBtnLbl; }, 1800);
      } catch (_e) {}
    };

    // Right-Column Two-Way Buy / Sell Direct Swap Terminal
    let swapSide = defaultSide;
    let swapCur = defaultCur;
    let swapSlip = defaultSlip;
    let sellBalanceRaw = "0";
    let sellBalanceUi = 0;
    let sellDecimals = 6;
    let sellExactRawOverride = null;
    let quoteTimer = null;

    async function fetchSellBalance(forceConnect = false) {
      if (!walletPubkey && forceConnect) {
        const conn = await connectPhantom();
        if (!conn) return false;
      }
      if (!walletPubkey) return false;
      const balEl = $("sell-bal-text");
      if (balEl) balEl.textContent = "⏳ Loading...";
      try {
        const r = await fetch(`/api/wallet/token-balance?wallet=${encodeURIComponent(walletPubkey)}&mint=${encodeURIComponent(data.mint)}`);
        const j = await r.json();
        if (r.ok) {
          sellBalanceRaw = String(j.amount_raw || "0");
          sellBalanceUi = Number(j.ui_amount || 0);
          sellDecimals = Number(j.decimals ?? 6);
          if (balEl) {
            balEl.textContent = `${sellBalanceUi.toLocaleString(undefined, { maximumFractionDigits: 4 })} ${data.symbol}`;
          }
          return true;
        }
      } catch (_e) {}
      if (balEl) balEl.textContent = `0 ${data.symbol}`;
      return false;
    }

    function renderSwapSide() {
      const body = $("swap-side-body");
      $("tab-swap-buy").className = "side-tab" + (swapSide === "BUY" ? " active-buy" : "");
      $("tab-swap-sell").className = "side-tab" + (swapSide === "SELL" ? " active-sell" : "");

      if (swapSide === "BUY" && isBlocked) {
        body.innerHTML = `
          <div class="sub-card" style="border-color:rgba(239,68,68,0.55)">
            <h4 style="color:var(--danger);margin:0 0 8px">🚨 ${esc(verdictText)}</h4>
            <p class="muted" style="margin:0">${esc(uiStrings?.block_no_swap || "Buy disabled due to critical honeypot trap flags.")}</p>
          </div>
        `;
        return;
      }

      if (swapSide === "SELL" && isNonTransferable) {
        body.innerHTML = `
          <div class="sub-card" style="border-color:rgba(239,68,68,0.55)">
            <h4 style="color:var(--danger);margin:0 0 8px">🚨 Non-Transferable Token</h4>
            <p class="muted" style="margin:0">Token-2022 NonTransferable extension prevents selling on-chain.</p>
          </div>
        `;
        return;
      }

      const isBuy = swapSide === "BUY";
      const solPill = isBuy ? (uiStrings?.pay_with_sol || "◎ Pay SOL") : (uiStrings?.recv_sol || "◎ Receive SOL");
      const usdcPill = isBuy ? (uiStrings?.pay_with_usdc || "💵 Pay USDC") : (uiStrings?.recv_usdc || "💵 Receive USDC");
      const slipOpts = isBuy ? [50, 100, 250] : [100, 250, 500];
      if (!slipOpts.includes(swapSlip)) swapSlip = isBuy ? defaultSlip : 250;

      const defaultInputVal = isBuy ? (swapCur === "SOL" ? "0.1" : "100") : (sellBalanceUi > 0 ? String(sellBalanceUi) : "1000");
      const actionBtnLbl = isBuy
        ? (uiStrings?.btn_instant_swap_tpl || "👻 Instant Swap {symbol} with Phantom").replace("{symbol}", data.symbol)
        : (uiStrings?.btn_instant_sell_tpl || "🏃 Instant Sell to {cur} (Phantom)").replace("{cur}", swapCur);
      const jupFallbackLbl = uiStrings?.open_jup_fallback || "↗ Or open on Jupiter";
      const balLbl = uiStrings?.lbl_balance || "Wallet Balance";

      body.innerHTML = `
        <div class="swap-toggle-row">
          <div class="swap-pills" id="swap-cur-pills">
            <button class="mini-pill${swapCur === "SOL" ? " active" : ""}" data-cur="SOL" type="button">${esc(solPill)}</button>
            <button class="mini-pill${swapCur === "USDC" ? " active" : ""}" data-cur="USDC" type="button">${esc(usdcPill)}</button>
          </div>
          <div class="swap-pills" id="swap-slip-pills" title="${esc(uiStrings?.slippage_lbl || "Slippage")}">
            ${slipOpts.map((bps) => `<button class="mini-pill${swapSlip === bps ? " active" : ""}" data-slip="${bps}" type="button">${bps / 100}%</button>`).join("")}
          </div>
        </div>
        ${!isBuy ? `
          <div class="bal-row">
            <span>${esc(balLbl)}: <strong id="sell-bal-text">${walletPubkey ? `${sellBalanceUi.toLocaleString(undefined, { maximumFractionDigits: 4 })} ${esc(data.symbol)}` : "--"}</strong></span>
            <button class="mini-pill" id="btn-refresh-bal" type="button">🔄 ${walletPubkey ? "Refresh" : "Connect"}</button>
          </div>
        ` : ""}
        <div class="row" style="margin-bottom:8px">
          <input id="swap-amt-input" type="number" value="${esc(defaultInputVal)}" min="0.0001" step="any" style="max-width:135px;font-weight:700" />
          <span id="swap-cur-badge" class="chip">${esc(isBuy ? swapCur : data.symbol)}</span>
          <div class="swap-pills" id="swap-preset-pills"></div>
        </div>
        <div id="swap-live-preview" class="swap-est-box">⏳ Calculating live Jupiter route...</div>
        <button class="btn ${isBuy ? "primary" : "warn-btn"} full" id="btn-direct-swap" type="button">${esc(actionBtnLbl)}</button>
        <div id="swap-status-box" class="muted mt-12 hidden"></div>
        <div class="swap-fallback-row">
          <span>Jupiter Router · 0.5% Guard</span>
          <a id="swap-jup-link" href="https://jup.ag" target="_blank" rel="noopener">${esc(jupFallbackLbl)}</a>
        </div>
      `;

      const renderPresets = () => {
        const wrap = $("swap-preset-pills");
        if (!wrap) return;
        wrap.innerHTML = "";
        if (isBuy) {
          const vals = swapCur === "SOL" ? ["0.05", "0.1", "0.5", "1"] : ["25", "100", "250", "500"];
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
        } else {
          [25, 50, 75, 100].forEach((pct) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "mini-pill";
            b.textContent = pct === 100 ? "MAX" : `${pct}%`;
            b.onclick = async () => {
              if (!walletPubkey || sellBalanceRaw === "0") {
                await fetchSellBalance(true);
              }
              if (BigInt(sellBalanceRaw) > 0n) {
                const rawPart = (BigInt(sellBalanceRaw) * BigInt(pct)) / 100n;
                sellExactRawOverride = pct === 100 ? sellBalanceRaw : rawPart.toString();
                const uiPart = Number(rawPart) / Math.pow(10, sellDecimals);
                $("swap-amt-input").value = String(Number(uiPart.toFixed(6)));
                refreshLiveQuote();
              }
            };
            wrap.appendChild(b);
          });
        }
      };

      const refreshLiveQuote = async () => {
        const previewEl = $("swap-live-preview");
        const amt = Number($("swap-amt-input")?.value || 0);
        if (!previewEl || !(amt > 0)) return;
        previewEl.textContent = "⏳ Fetching live Jupiter quote...";
        const inTok = isBuy ? swapCur : data.mint;
        const outTok = isBuy ? data.mint : swapCur;
        const rawParam = (!isBuy && sellExactRawOverride) ? `&input_amount_raw=${encodeURIComponent(sellExactRawOverride)}` : "";
        try {
          const qUrl = `/api/swap/quote?input_token=${encodeURIComponent(inTok)}&output_token=${encodeURIComponent(outTok)}&amount=${encodeURIComponent(amt)}${rawParam}&slippage_bps=${swapSlip}&lang=${encodeURIComponent(currentLang)}`;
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
          const outSym = sw.output_symbol || (isBuy ? data.symbol : swapCur);
          const estText = estOut > 0
            ? `${estOut.toLocaleString(undefined, { maximumFractionDigits: estOut >= 10 ? 2 : 5 })} ${esc(outSym)}`
            : esc(outSym);
          previewEl.innerHTML = `<strong>${esc(estLbl)}:</strong> ≈ ${estText} <span class="muted">(~${fmtUsd(sw.amount_usd)})</span><br/><span class="muted">Route: ${esc(routeStr)} · Impact: ${esc(sw.price_impact_pct)}%</span>`;
          if (sw.jupiter_web_url && $("swap-jup-link")) $("swap-jup-link").href = sw.jupiter_web_url;
        } catch (_err) {
          previewEl.textContent = "⚠️ Live quote temporarily unavailable — try Jupiter link below.";
        }
      };

      $("swap-cur-pills").querySelectorAll("button").forEach((btn) => {
        btn.onclick = () => {
          swapCur = btn.dataset.cur;
          renderSwapSide();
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
        sellExactRawOverride = null;
        if (quoteTimer) clearTimeout(quoteTimer);
        quoteTimer = setTimeout(refreshLiveQuote, 320);
      });

      if (!isBuy && $("btn-refresh-bal")) {
        $("btn-refresh-bal").onclick = async () => {
          await fetchSellBalance(true);
          if (sellBalanceUi > 0) {
            sellExactRawOverride = sellBalanceRaw;
            $("swap-amt-input").value = String(sellBalanceUi);
            refreshLiveQuote();
          }
        };
        if (walletPubkey) fetchSellBalance(false);
      }

      renderPresets();
      refreshLiveQuote();

      $("btn-direct-swap").onclick = async () => {
        const amt = Number($("swap-amt-input")?.value || 0);
        const stBox = $("swap-status-box");
        stBox.classList.remove("hidden");
        if (!(amt > 0)) {
          stBox.textContent = "Please enter a valid swap amount.";
          return;
        }
        const provider = getPhantom();
        if (!provider) {
          const jupHref = $("swap-jup-link")?.href || "https://jup.ag";
          stBox.innerHTML = `Phantom extension not detected. <a href="${esc(jupHref)}" target="_blank" rel="noopener"><strong>↗ Complete swap on Jupiter</strong></a>`;
          return;
        }
        const inTok = isBuy ? swapCur : data.mint;
        const outTok = isBuy ? data.mint : swapCur;
        try {
          stBox.textContent = "👻 Connecting Phantom wallet...";
          const conn = await connectPhantom();
          if (!conn) return;
          stBox.textContent = `⚡ Building live Jupiter ${isBuy ? `${swapCur} → ${data.symbol}` : `${data.symbol} → ${swapCur}`} transaction...`;
          const payload = {
            input_token: inTok,
            output_token: outTok,
            input_amount: amt,
            slippage_bps: swapSlip,
            user_public_key: conn.pubkey,
            lang: currentLang,
          };
          if (!isBuy && sellExactRawOverride) payload.input_amount_raw = Number(sellExactRawOverride);

          const sRes = await fetch("/api/swap/build", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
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
          stBox.textContent = `👻 Please approve in Phantom...`;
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
                input_symbol: sw.input_symbol || (isBuy ? swapCur : data.symbol),
                input_amount: sw.input_amount || amt,
                output_symbol: sw.output_symbol || (isBuy ? data.symbol : swapCur),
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

    $("tab-swap-buy").onclick = () => {
      swapSide = "BUY";
      renderSwapSide();
    };
    $("tab-swap-sell").onclick = () => {
      swapSide = "SELL";
      renderSwapSide();
    };
    renderSwapSide();
  }

  // Event listeners
  $("lang-select").onchange = (ev) => {
    loadI18n(ev.target.value).then(() => {
      runQuickAudit(activeTokenMint || $("token-input").value, true);
      loadTrendingSpotlight();
    });
  };
  $("btn-connect-wallet").onclick = async () => {
    const conn = await connectPhantom();
    if (!conn) alert("Phantom wallet extension not detected.");
  };
  $("token-input").addEventListener("input", () => { activeTokenMint = ""; });
  $("btn-scan").onclick = () => runQuickAudit($("token-input").value, false);
  $("token-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") runQuickAudit($("token-input").value, false);
  });

  const urlTok = (params.get("token") || "").trim();
  if (urlTok) $("token-input").value = urlTok;

  loadI18n(currentLang).then(async () => {
    const trend = await loadTrendingSpotlight();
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
