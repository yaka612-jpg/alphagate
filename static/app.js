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
    return p && (p.isPhantom || p.signAndSendTransaction) ? p : null;
  }

  function buildPhantomDeepLink(mint = "", extraParams = "") {
    const u = new URL(`${window.location.origin}/${currentLang}`);
    if (mint) u.searchParams.set("token", mint);
    u.searchParams.set("inapp", "1");
    if (extraParams) {
      new URLSearchParams(extraParams).forEach((v, k) => u.searchParams.set(k, v));
    }
    return `https://phantom.app/ul/browse/${encodeURIComponent(u.toString())}?ref=${encodeURIComponent(window.location.origin)}`;
  }

  function buildSolflareDeepLink(mint = "", extraParams = "") {
    const u = new URL(`${window.location.origin}/${currentLang}`);
    if (mint) u.searchParams.set("token", mint);
    u.searchParams.set("inapp", "1");
    if (extraParams) {
      new URLSearchParams(extraParams).forEach((v, k) => u.searchParams.set(k, v));
    }
    return `https://solflare.com/ul/v1/browse/${encodeURIComponent(u.toString())}?ref=${encodeURIComponent(window.location.origin)}`;
  }

  function copyByLang(map) {
    return map[currentLang] || map.en;
  }

  async function deserializeAnySolanaTx(b64) {
    const web3 = await import("https://esm.sh/@solana/web3.js@1.95.8");
    const rawBytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    try {
      return web3.VersionedTransaction.deserialize(rawBytes);
    } catch (_e) {
      return web3.Transaction.from(rawBytes);
    }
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

    const dq = data.data_quality || { mint_verified: true, whales_verified: true, market_verified: true, fully_verified: true };
    const unvLbl = copyByLang({ "zh-TW": "⚠️ 未能驗證", "zh-CN": "⚠️ 未能验证", ko: "⚠️ 미검증", vi: "⚠️ Chưa xác minh", en: "⚠️ Unverified" });
    const mintStatus = !dq.mint_verified ? unvLbl : (data.mint_authority ? (uiStrings?.status_active || "⚠️ Active") : (uiStrings?.status_revoked || "✅ Revoked"));
    const freezeStatus = !dq.mint_verified ? unvLbl : (data.freeze_authority ? (uiStrings?.status_active || "⚠️ Active") : (uiStrings?.status_revoked || "✅ Revoked"));
    const washStatus = !dq.market_verified ? unvLbl : (data.wash_trade_flag ? (uiStrings?.status_warn || "⚠️ Suspicious") : (uiStrings?.status_clean || "✅ Clean"));
    const slipTxt = data.est_exit_slippage_bps == null ? unvLbl : `${(Number(data.est_exit_slippage_bps) / 100).toFixed(2)}%`;
    const whalesTxt = data.top10_whales_pct == null ? (dq.whales_verified ? "N/A" : unvLbl) : `${data.top10_whales_pct}%`;
    const programTxt = dq.mint_verified ? (data.token_program || "spl-token") : unvLbl;
    const priceTxt = dq.market_verified ? fmtPrice(data.price_usd) : esc(unvLbl);
    const tvlTxt = dq.market_verified ? fmtUsd(data.tvl_usd) : esc(unvLbl);
    const volTxt = dq.market_verified ? fmtUsd(data.volume_24h_usd) : esc(unvLbl);
    const dqBanner = dq.fully_verified ? "" : `<div class="sub-card" style="border-color:rgba(245,158,11,0.55);margin-bottom:12px;font-size:0.84rem">${esc(copyByLang({
      "zh-TW": "⚠️ 部分鏈上／市場數據暫時未能驗證，評分已自動降級。「未能驗證」唔代表安全，請自行再核實。",
      "zh-CN": "⚠️ 部分链上／市场数据暂时未能验证，评分已自动降级。“未能验证”不代表安全，请自行再核实。",
      ko: "⚠️ 일부 온체인/시장 데이터를 확인하지 못해 점수가 자동 하향되었습니다. '미검증'은 안전을 의미하지 않습니다.",
      vi: "⚠️ Một số dữ liệu on-chain/thị trường chưa xác minh được, điểm đã tự động hạ. 'Chưa xác minh' không có nghĩa là an toàn.",
      en: "⚠️ Some on-chain / market data could not be verified right now, so the score was capped. 'Unverified' does NOT mean safe.",
    }))}</div>`;
    const extList = (data.extensions && data.extensions.length) ? data.extensions.join(", ") : "None";
    const flagsHtml = (data.localized_flags && data.localized_flags.length)
      ? `<ul class="clean-list" style="margin-top:10px">${data.localized_flags.map((f) => `<li>⚠️ ${esc(f)}</li>`).join("")}</ul>`
      : `<p style="color:var(--primary);font-weight:700;margin:10px 0 0">${esc(uiStrings?.no_traps_msg || "✅ No critical traps detected.")}</p>`;

    const buyTabLbl = (uiStrings?.tab_buy_tpl || "🟢 Buy {symbol}").replace("{symbol}", data.symbol);
    const sellTabLbl = uiStrings?.tab_sell_tpl || "🏃 Sell / Exit";
    const shareBtnLbl = uiStrings?.btn_share_report || "📋 Copy Safety Card (TG/X)";

    const defaultSide = (params.get("side") === "SELL" || (isBlocked && !isNonTransferable)) ? "SELL" : "BUY";
    const defaultCur = String(data.symbol || "").toUpperCase() === "SOL" ? "USDC" : "SOL";
    const defaultSlip = Number(data.tvl_usd || 0) < 200000 ? 250 : 100;

    const unlockUsdc = Number(data.unlock_x402_price_usdc || 0.15).toFixed(2);
    const unlockSol = Number(data.unlock_x402_price_sol || 0.0008).toFixed(4);
    const dossierTitle = copyByLang({
      "zh-TW": "🔒 Top-10 持倉帳戶明細 & 四級賣出報價表",
      "zh-CN": "🔒 Top-10 持仓账户明细 & 四级卖出报价表",
      ko: "🔒 Top-10 보유 계정 & 4단계 매도 견적표",
      vi: "🔒 Top-10 tài khoản nắm giữ & Bảng báo giá bán 4 mức",
      en: "🔒 Top-10 Holder Accounts & 4-Tier Sell Quote Ladder",
    });
    const dossierSub = copyByLang({
      "zh-TW": "頭十大持倉帳戶（連 Solscan 可追查持有人，可能包括 LP 池／交易所）＋ 用 Jupiter 實時報價計算 $500 / $2K / $5K / $10K 賣出淨得金額（報價失敗會標示「估算」）。",
      "zh-CN": "前十大持仓账户（附 Solscan 链接可追查持有人，可能包括 LP 池／交易所）＋ 用 Jupiter 实时报价计算 $500 / $2K / $5K / $10K 卖出净得金额（报价失败会标示“估算”）。",
      ko: "상위 10개 보유 토큰 계정(Solscan 링크, LP/거래소 포함 가능) + Jupiter 실시간 견적 기반 $500~$10K 매도 수령액(견적 실패 시 '추정' 표시).",
      en: "Top-10 holder token accounts (Solscan links; may include LP pools / exchanges) + $500 / $2K / $5K / $10K sell proceeds from live Jupiter quotes (marked 'estimate' if a quote fails).",
    });
    const unlockSolBtnLbl = copyByLang({
      "zh-TW": `👻 一鍵解鎖 (~${unlockSol} SOL · $${unlockUsdc})`,
      "zh-CN": `👻 一键解锁 (~${unlockSol} SOL · $${unlockUsdc})`,
      ko: `👻 원클릭 잠금해제 (~${unlockSol} SOL · $${unlockUsdc})`,
      en: `👻 1-Click Unlock (~${unlockSol} SOL · $${unlockUsdc})`,
    });
    const unlockUsdcBtnLbl = copyByLang({
      "zh-TW": `💵 用 ${unlockUsdc} USDC 解鎖`,
      "zh-CN": `💵 用 ${unlockUsdc} USDC 解锁`,
      ko: `💵 ${unlockUsdc} USDC 결제`,
      en: `💵 Pay ${unlockUsdc} USDC`,
    });

    const alts = Array.isArray(data.safe_alternatives) ? data.safe_alternatives : [];
    const altHeader = guard !== "ALLOW"
      ? copyByLang({
          "zh-TW": "💡 呢隻幣有風險警示？以下係鏈上已驗證或老牌高流動性嘅選擇（唔係投資建議）：",
          "zh-CN": "💡 该币有风险警示？以下是链上已验证或老牌高流动性的选择（非投资建议）：",
          ko: "💡 위험 플래그 감지! 온체인 검증 완료 또는 대형 유동성 코인 (투자 조언 아님):",
          vi: "💡 Coin này có cảnh báo? Các lựa chọn đã xác minh on-chain hoặc blue-chip thanh khoản cao (không phải lời khuyên đầu tư):",
          en: "💡 Risk flags on this coin? On-chain verified or established high-liquidity alternatives (not financial advice):",
        })
      : copyByLang({
          "zh-TW": "🔎 其他鏈上已驗證／老牌幣（撳入去睇完整報告）：",
          "zh-CN": "🔎 其他链上已验证／老牌币（点进去看完整报告）：",
          ko: "🔎 다른 검증 완료/대형 코인 (전체 리포트 보기):",
          en: "🔎 Other verified / established coins (open full report):",
        });
    const safeAltHtml = alts.length
      ? `
        <div class="safe-alt-box${guard !== "ALLOW" ? " from-trap" : ""}">
          <div class="safe-alt-title">${esc(altHeader)}</div>
          <div class="safe-alt-grid" id="safe-alt-grid">
            ${alts.map((a) => `
              <button type="button" class="safe-alt-item" data-alt-mint="${esc(a.mint)}" data-alt-sym="${esc(a.symbol)}">
                <div class="safe-alt-top">
                  <span>${a.verification === "blue_chip" ? "🏛" : "✅"} $${esc(a.symbol)}</span>
                  <span class="safe-alt-cta">🔎 Check →</span>
                </div>
                <div class="muted" style="font-size:0.76rem">${a.verification === "blue_chip" ? "Blue-chip" : `On-chain verified · ${esc(a.est_safety_score)}/100`}${a.tvl_usd != null ? ` · TVL ${fmtUsd(a.tvl_usd)}` : ""}</div>
              </button>
            `).join("")}
          </div>
        </div>
      `
      : "";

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

          ${dqBanner}
          <div class="metrics-3">
            <div class="metric-box"><small>${esc(uiStrings?.lbl_price || "Price")}</small><strong>${priceTxt}</strong></div>
            <div class="metric-box"><small>${esc(uiStrings?.lbl_liquidity || "Liquidity")}</small><strong>${tvlTxt}</strong></div>
            <div class="metric-box"><small>${esc(uiStrings?.lbl_vol24 || "24h Volume")}</small><strong>${volTxt}</strong></div>
          </div>

          <div class="check-grid">
            <div class="check-item"><small>${esc(uiStrings?.chk_program || "Token Program")}</small><strong>${esc(programTxt)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_mint_auth || "Mint Authority")}</small><strong>${esc(mintStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_freeze_auth || "Freeze Authority")}</small><strong>${esc(freezeStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_whales || "Top-10 Whales")}</small><strong>${esc(whalesTxt)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_wash || "Wash Volume")}</small><strong>${esc(washStatus)}</strong></div>
            <div class="check-item"><small>${esc(uiStrings?.chk_slippage || "Exit Slippage ($5K)")}</small><strong>${esc(slipTxt)}</strong></div>
          </div>

          ${data.is_token_2022 ? `<p class="muted" style="margin:6px 0 0">Token-2022 Extensions: <code>${esc(extList)}</code></p>` : ""}
          ${flagsHtml}

          <div class="dossier-box" id="dossier-unlock-box">
            <div class="dossier-head">
              <h4>${esc(dossierTitle)}</h4>
              <span class="chip">⚡ x402 Instant</span>
            </div>
            <div class="muted" style="font-size:0.83rem">${esc(dossierSub)}</div>
            <div class="blur-preview">
              <span>#1 <span class="blur-tag">████...████ (██%)</span></span> ·
              <span>#2 <span class="blur-tag">████...████ (██%)</span></span> ·
              <span>$500→<span class="blur-tag">$███</span> | $10K→<span class="blur-tag">$█,███</span></span>
            </div>
            <div class="dossier-actions">
              <button class="btn primary small" id="btn-unlock-sol" type="button">${esc(unlockSolBtnLbl)}</button>
              <button class="btn secondary small" id="btn-unlock-usdc" type="button">${esc(unlockUsdcBtnLbl)}</button>
            </div>
            <div id="dossier-status" class="muted mt-12 hidden" style="font-size:0.82rem"></div>
          </div>

          ${safeAltHtml}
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
        `• Mint/Freeze: ${mintStatus} / ${freezeStatus} | Top-10 Whales: ${whalesTxt}`,
        `• TVL: ${dq.market_verified ? fmtUsd(data.tvl_usd) : unvLbl} | 24h Vol: ${dq.market_verified ? fmtUsd(data.volume_24h_usd) : unvLbl} | Exit Slippage: ${slipTxt}`,
        `NFA / DYOR`,
        `👉 Free Check + 1-Click Buy/Sell: ${shareUrl}`,
      ].join("\n");
      try {
        await navigator.clipboard.writeText(cardText);
        ev.target.textContent = uiStrings?.copied_toast || "✅ Copied!";
        setTimeout(() => { ev.target.textContent = shareBtnLbl; }, 1800);
      } catch (_e) {}
    };

    // Safe Alternative Movers 1-Click Switch
    if ($("safe-alt-grid")) {
      $("safe-alt-grid").querySelectorAll(".safe-alt-item").forEach((btn) => {
        btn.onclick = () => {
          const m = btn.dataset.altMint;
          const s = btn.dataset.altSym;
          if (!m) return;
          $("token-input").value = s || m;
          activeTokenMint = m;
          renderSpotlightChips(spotlightList, m);
          runQuickAudit(m, false);
          window.scrollTo({ top: 0, behavior: "smooth" });
        };
      });
    }

    // 1-Click Micro-Pay Dossier Renderer & Unlock Flow
    function renderUnlockedDossier(dos) {
      const dBox = $("dossier-unlock-box");
      if (!dBox) return;
      dBox.classList.add("unlocked");
      const whales = Array.isArray(dos.top10_whales) ? dos.top10_whales : [];
      const ladder = Array.isArray(dos.exit_slippage_ladder) ? dos.exit_slippage_ladder : [];
      const whaleRows = whales.length
        ? `
          <table style="margin-top:10px">
            <thead><tr><th>#</th><th>Holder Account</th><th>Balance</th><th>% Supply</th></tr></thead>
            <tbody>
              ${whales.map((w) => `
                <tr>
                  <td>#${esc(w.rank)}</td>
                  <td><a href="${esc(w.solscan_url)}" target="_blank" rel="noopener"><code>${esc(String(w.address || "").slice(0, 6))}...${esc(String(w.address || "").slice(-4))}</code> ↗</a></td>
                  <td>${Number(w.ui_amount || 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}</td>
                  <td><strong>${w.pct_of_supply != null ? esc(w.pct_of_supply) + "%" : "N/A"}</strong></td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        `
        : `<p class="muted" style="margin:8px 0">${esc(unvLbl)} — holder accounts unavailable right now.</p>`;

      const ladderHtml = ladder.length
        ? `
          <div class="ladder-grid">
            ${ladder.map((l) => `
              <div class="ladder-cell">
                <span class="muted">Sell $${Number(l.trade_size_usd).toLocaleString()}</span>
                <strong>${l.est_net_usd != null ? "~" + fmtUsd(l.est_net_usd) : esc(unvLbl)}</strong>
                <span class="muted">${l.est_slippage_pct != null ? `Slip ${esc(l.est_slippage_pct)}% (${esc(l.risk_level)})` : ""}</span>
                <span class="muted" style="font-size:0.72rem">${l.method === "jupiter_live" ? "⚡ Jupiter live quote" : (l.method === "estimate" ? "≈ estimate" : "")}</span>
              </div>
            `).join("")}
          </div>
        `
        : "";

      dBox.innerHTML = `
        <div class="dossier-head">
          <h4>🔓 ${esc(data.symbol)} Whale &amp; Exit Impact Dossier</h4>
          <span class="chip allow">✅ Unlocked</span>
        </div>
        <div class="muted" style="font-size:0.82rem">Top-1: <strong>${dos.top1_whale_pct != null ? esc(dos.top1_whale_pct) + "%" : "N/A"}</strong> · Top-3: <strong>${dos.top3_whales_pct != null ? esc(dos.top3_whales_pct) + "%" : "N/A"}</strong> · Top-10: <strong>${dos.top10_whales_pct != null ? esc(dos.top10_whales_pct) + "%" : "N/A"}</strong></div>
        <div class="muted" style="font-size:0.74rem;margin-top:4px">${esc(dos.holder_accounts_note || "")}</div>
        ${ladderHtml}
        ${whaleRows}
      `;
    }

    try {
      const cachedDos = sessionStorage.getItem(`ag_dossier:${data.mint}`);
      if (cachedDos) renderUnlockedDossier(JSON.parse(cachedDos));
    } catch (_e) {}

    async function runMicroUnlock(currency = "SOL") {
      const stEl = $("dossier-status");
      if (!stEl) return;
      stEl.classList.remove("hidden");
      if (!getPhantom()) {
        window.location.href = buildPhantomDeepLink(data.mint, "unlock=1");
        return;
      }
      try {
        stEl.textContent = "👻 Connecting Phantom wallet...";
        const conn = await connectPhantom();
        if (!conn) return;
        stEl.textContent = `⚡ Building ${currency} micro-payment...`;
        const bRes = await fetch("/api/pay/build-tx", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ plan: "x402_dossier", currency, payer: conn.pubkey, lang: currentLang }),
        });
        const bData = await bRes.json();
        if (!bRes.ok || !bData.transaction) {
          stEl.textContent = `⚠️ ${bData.error || "Unable to build transaction (if using USDC, try SOL button instead)."}`;
          return;
        }
        stEl.textContent = "👻 Approve micro-unlock in Phantom...";
        const txObj = await deserializeAnySolanaTx(bData.transaction);
        const signed = await conn.provider.signAndSendTransaction(txObj);
        const txSig = signed?.signature || "";
        if (!txSig) {
          stEl.textContent = "⚠️ Signature was not returned by wallet.";
          return;
        }
        for (let attempt = 1; attempt <= 12; attempt++) {
          stEl.textContent = `⏳ Confirming on Solana (${txSig.slice(0, 8)}... · ${attempt}/12)...`;
          await new Promise((r) => setTimeout(r, 1600));
          const dRes = await fetch(`/api/pro/dossier?token=${encodeURIComponent(data.mint)}&lang=${encodeURIComponent(currentLang)}`, {
            headers: { "X-Payment-Signature": txSig, "X-Payment-Claim": bData.claim_token || "" },
          });
          if (dRes.ok) {
            const dos = await dRes.json();
            try { sessionStorage.setItem(`ag_dossier:${data.mint}`, JSON.stringify(dos)); } catch (_e) {}
            renderUnlockedDossier(dos);
            return;
          }
        }
        stEl.innerHTML = `⏳ Submitted (<a href="https://solscan.io/tx/${encodeURIComponent(txSig)}" target="_blank" rel="noopener">Solscan ↗</a>) — network busy, please wait 5s and retry.`;
      } catch (err) {
        stEl.textContent = `Phantom: ${err?.message || err}`;
      }
    }

    if ($("btn-unlock-sol")) $("btn-unlock-sol").onclick = () => runMicroUnlock("SOL");
    if ($("btn-unlock-usdc")) $("btn-unlock-usdc").onclick = () => runMicroUnlock("USDC");
    if (params.get("unlock") === "1" && $("dossier-unlock-box")) {
      setTimeout(() => $("dossier-unlock-box")?.scrollIntoView({ behavior: "smooth", block: "center" }), 250);
    }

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

      const hasPhantomExt = Boolean(getPhantom());
      const defaultInputVal = isBuy ? (swapCur === "SOL" ? "0.1" : "100") : (sellBalanceUi > 0 ? String(sellBalanceUi) : "1000");
      const actionBtnLbl = !hasPhantomExt
        ? copyByLang({
            "zh-TW": `👻 用 Phantom App 一鍵${isBuy ? "買入" : "賣出"} ${data.symbol}`,
            "zh-CN": `👻 用 Phantom App 一键${isBuy ? "买入" : "卖出"} ${data.symbol}`,
            ko: `👻 Phantom 앱으로 ${data.symbol} 원클릭 스왑`,
            en: `👻 Open in Phantom App to ${isBuy ? "Buy" : "Sell"} ${data.symbol}`,
          })
        : (isBuy
            ? (uiStrings?.btn_instant_swap_tpl || "👻 Instant Swap {symbol} with Phantom").replace("{symbol}", data.symbol)
            : (uiStrings?.btn_instant_sell_tpl || "🏃 Instant Sell to {cur} (Phantom)").replace("{cur}", swapCur));
      const balLbl = uiStrings?.lbl_balance || "Wallet Balance";
      const phantomDeepHref = buildPhantomDeepLink(data.mint, `side=${swapSide}`);
      const solflareDeepHref = buildSolflareDeepLink(data.mint, `side=${swapSide}`);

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
        <div class="muted" style="font-size:0.74rem;margin-top:8px">${esc(copyByLang({
          "zh-TW": `Phantom 簽名畫面會顯示一筆 0.5% 平台費轉去 AlphaGate 錢包 (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)})，屬正常收費。NFA / DYOR。`,
          "zh-CN": `Phantom 签名画面会显示一笔 0.5% 平台费转给 AlphaGate 钱包 (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)})，属正常收费。NFA / DYOR。`,
          ko: `Phantom 서명 화면에 AlphaGate 지갑(${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)})으로의 0.5% 수수료가 표시됩니다. NFA / DYOR.`,
          en: `Your wallet will show a 0.5% platform fee transfer to the AlphaGate wallet (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)}). NFA / DYOR.`,
        }))}</div>
        <div class="swap-fallback-row">
          <span>${esc(copyByLang({ "zh-TW": "Jupiter 路由 · AlphaGate 收 0.5% 平台費", "zh-CN": "Jupiter 路由 · AlphaGate 收 0.5% 平台费", ko: "Jupiter 라우팅 · AlphaGate 플랫폼 수수료 0.5%", en: "Jupiter routing · 0.5% AlphaGate platform fee" }))}</span>
          ${!hasPhantomExt
            ? `<span class="swap-pills"><a class="mini-pill" href="${esc(phantomDeepHref)}">👻 Phantom App</a><a class="mini-pill" href="${esc(solflareDeepHref)}">☀️ Solflare App</a></span>`
            : `<span>👻 Phantom Ready</span>`}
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
        } catch (_err) {
          previewEl.textContent = "⚠️ Live quote temporarily unavailable — please retry in a moment.";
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
          window.location.href = buildPhantomDeepLink(data.mint, `side=${swapSide}`);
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
            stBox.textContent = "⚠️ Route liquidity temporarily unavailable for this amount — try adjusting slippage or amount.";
            return;
          }
          stBox.textContent = `👻 Please approve in Phantom...`;
          const txObj = await deserializeAnySolanaTx(sw.swap_transaction_b64);
          const signed = await conn.provider.signAndSendTransaction(txObj);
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
    if (!getPhantom()) {
      window.location.href = buildPhantomDeepLink(activeTokenMint || "");
      return;
    }
    await connectPhantom();
  };
  if (params.get("inapp") === "1" && getPhantom()) {
    connectPhantom().catch(() => {});
  }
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
