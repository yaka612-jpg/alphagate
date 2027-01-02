(() => {
  const SUPPORTED = ["en", "zh-TW", "zh-CN", "vi", "ko", "es", "pt-BR", "ru"];
  const pathSeg = window.location.pathname.replace(/^\/+|\/+$/g, "");
  const params = new URLSearchParams(window.location.search);
  let currentLang = SUPPORTED.includes(params.get("lang"))
    ? params.get("lang")
    : (SUPPORTED.includes(pathSeg) ? pathSeg : "en");
  let uiStrings = null;
  let walletPubkey = "";
  let activeWallet = null;
  let activeTokenMint = "";
  let spotlightList = [];
  let autoUnlockTriggered = false;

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

  const B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

  function encodeBase58(bytes) {
    if (!(bytes instanceof Uint8Array) || bytes.length === 0) return "";
    const digits = [0];
    for (let i = 0; i < bytes.length; i++) {
      let carry = bytes[i];
      for (let j = 0; j < digits.length; j++) {
        carry += digits[j] << 8;
        digits[j] = carry % 58;
        carry = (carry / 58) | 0;
      }
      while (carry > 0) {
        digits.push(carry % 58);
        carry = (carry / 58) | 0;
      }
    }
    let out = "";
    for (let i = 0; i < bytes.length && bytes[i] === 0; i++) out += "1";
    for (let i = digits.length - 1; i >= 0; i--) out += B58_ALPHABET[digits[i]];
    return out;
  }

  function base64ToBytes(b64) {
    return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  }

  function bytesToBase64(bytes) {
    let bin = "";
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }

  function isUserRejection(err) {
    const msg = String(err?.message || err || "");
    return err?.code === 4001 || /reject|cancel|denied|declined/i.test(msg);
  }

  async function broadcastSignedBytes(signedBytes) {
    const res = await fetch("/api/solana/send-raw-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ signed_tx_b64: bytesToBase64(signedBytes) }),
    });
    const j = await res.json();
    if (!res.ok || !j.signature) {
      throw new Error(j.error || "Failed to broadcast signed transaction.");
    }
    return String(j.signature);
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

  function buildMetaMaskDeepLink(mint = "", extraParams = "") {
    const u = new URL(`${window.location.origin}/${currentLang}`);
    if (mint) u.searchParams.set("token", mint);
    u.searchParams.set("inapp", "1");
    if (extraParams) {
      new URLSearchParams(extraParams).forEach((v, k) => u.searchParams.set(k, v));
    }
    return `https://metamask.app.link/dapp/${u.host}${u.pathname}${u.search}`;
  }

  function currentDeepLinkExtra(more = "") {
    const out = new URLSearchParams(more || "");
    if (params.get("unlock") === "1") out.set("unlock", "1");
    if (params.get("setup_wsol") === "1") out.set("setup_wsol", "1");
    if (params.get("api") === "1") out.set("api", "1");
    return out.toString();
  }

  function copyByLang(map) {
    return map[currentLang] || map.en;
  }

  async function deserializeAnySolanaTx(b64) {
    const web3 = await import("https://esm.sh/@solana/web3.js@1.95.8");
    const rawBytes = base64ToBytes(b64);
    try {
      return web3.VersionedTransaction.deserialize(rawBytes);
    } catch (_e) {
      return web3.Transaction.from(rawBytes);
    }
  }

  // Solana Wallet Standard Registry + MetaMask Multichain Bridge
  const standardWallets = [];
  const registryApi = {
    register(...newWallets) {
      for (const w of newWallets) {
        if (w && !standardWallets.includes(w)) {
          standardWallets.push(w);
        }
      }
      return () => {};
    },
  };
  try {
    window.addEventListener("wallet-standard:register-wallet", (ev) => {
      if (typeof ev?.detail === "function") ev.detail(registryApi);
    });
    window.dispatchEvent(new CustomEvent("wallet-standard:app-ready", { detail: registryApi }));
  } catch (_e) {}

  let metaMaskBridgeAttempted = false;
  async function ensureMetaMaskSolanaBridge() {
    const hasMm = standardWallets.some((w) => /metamask/i.test(String(w?.name || "")));
    if (hasMm || metaMaskBridgeAttempted || !window.ethereum) return;
    metaMaskBridgeAttempted = true;
    try {
      const bridgePromise = (async () => {
        const [{ getMultichainClient, getDefaultTransport }, { registerSolanaWalletStandard }] = await Promise.all([
          import("https://esm.sh/@metamask/multichain-api-client@1.3.0"),
          import("https://esm.sh/@metamask/solana-wallet-standard@1.0.0"),
        ]);
        const client = getMultichainClient({ transport: getDefaultTransport() });
        registerSolanaWalletStandard({ client });
        for (const w of standardWallets) {
          if (/metamask/i.test(String(w?.name || ""))) {
            w._preferServerBroadcast = true;
          }
        }
      })();
      await Promise.race([
        bridgePromise,
        new Promise((resolve) => setTimeout(resolve, 4000)),
      ]);
    } catch (_e) {}
  }

  function isSolanaStandardWallet(w) {
    if (!w || !w.features?.["standard:connect"]) return false;
    const chains = Array.isArray(w.chains) ? w.chains : [];
    const hasSolChain = chains.some((c) => String(c).startsWith("solana:"));
    const hasSolFeat = Boolean(w.features["solana:signAndSendTransaction"] || w.features["solana:signTransaction"]);
    return hasSolChain || hasSolFeat;
  }

  function walletEmoji(name) {
    const low = String(name || "").toLowerCase();
    if (low.includes("metamask")) return "🦊";
    if (low.includes("phantom")) return "👻";
    if (low.includes("solflare")) return "☀️";
    if (low.includes("backpack")) return "🎒";
    if (low.includes("okx")) return "⭕";
    return "🔗";
  }

  function pickSolanaAccount(accounts) {
    const list = Array.isArray(accounts) ? accounts : [];
    return (
      list.find((acc) => {
        const addr = String(acc?.address || "");
        if (!addr || addr.startsWith("0x")) return false;
        const ch = Array.isArray(acc?.chains) ? acc.chains : [];
        return ch.some((c) => String(c).startsWith("solana:")) || (addr.length >= 32 && addr.length <= 44);
      }) || null
    );
  }

  function makeStandardAdapter(w) {
    const wName = String(w.name || "Solana Wallet");
    const emoji = walletEmoji(wName);
    let connectedAccount = null;
    return {
      id: `std:${wName.toLowerCase().replace(/[^a-z0-9]+/g, "_")}`,
      name: wName,
      emoji,
      detected: true,
      kind: "standard",
      async connect() {
        const res = await w.features["standard:connect"].connect();
        const acc = pickSolanaAccount(res?.accounts || w.accounts);
        if (!acc) {
          if (/metamask/i.test(wName)) {
            throw new Error(copyByLang({
              "zh-TW": "🦊 未偵測到 MetaMask Solana 帳戶：請確認電腦版 MetaMask 已更新至最新版（v12.18+），並喺 MetaMask 頂部點選帳號 →「Add account → Solana account」新增 Solana 地址後再試。",
              "zh-CN": "🦊 未检测到 MetaMask Solana 账户：请确认电脑版 MetaMask 已更新至最新版（v12.18+），并在 MetaMask 顶部点击账号 →「Add account → Solana account」新增 Solana 地址后再试。",
              en: "🦊 No MetaMask Solana account detected: make sure MetaMask Extension is updated (v12.18+), click the account selector at the top of MetaMask → 'Add account → Solana account', then retry.",
            }));
          }
          throw new Error(`No Solana account found in ${wName}.`);
        }
        connectedAccount = acc;
        return String(acc.address);
      },
      async signAndSendBase64(txB64) {
        if (!connectedAccount) {
          await this.connect();
        }
        const chain =
          (connectedAccount.chains || w.chains || []).find(
            (c) => c === "solana:mainnet" || String(c).startsWith("solana:")
          ) || "solana:mainnet";
        const rawBytes = base64ToBytes(txB64);
        const preferServer = Boolean(w._preferServerBroadcast || /metamask/i.test(wName));
        const signOnlyFeat = w.features?.["solana:signTransaction"];
        const signSendFeat = w.features?.["solana:signAndSendTransaction"];

        if (preferServer && signOnlyFeat) {
          const outs = await signOnlyFeat.signTransaction({ account: connectedAccount, transaction: rawBytes, chain });
          const first = Array.isArray(outs) ? outs[0] : outs;
          const signedTx = first?.signedTransaction;
          if (!(signedTx instanceof Uint8Array)) throw new Error(`${wName} did not return signed bytes.`);
          return await broadcastSignedBytes(signedTx);
        }

        if (signSendFeat) {
          try {
            const outs = await signSendFeat.signAndSendTransaction({ account: connectedAccount, transaction: rawBytes, chain });
            const first = Array.isArray(outs) ? outs[0] : outs;
            const sigRaw = first?.signature;
            if (!sigRaw) throw new Error(`${wName} did not return a signature.`);
            return sigRaw instanceof Uint8Array ? encodeBase58(sigRaw) : String(sigRaw);
          } catch (err) {
            if (!isUserRejection(err) && signOnlyFeat) {
              const outs = await signOnlyFeat.signTransaction({ account: connectedAccount, transaction: rawBytes, chain });
              const first = Array.isArray(outs) ? outs[0] : outs;
              const signedTx = first?.signedTransaction;
              if (signedTx instanceof Uint8Array) {
                return await broadcastSignedBytes(signedTx);
              }
            }
            throw err;
          }
        }

        if (signOnlyFeat) {
          const outs = await signOnlyFeat.signTransaction({ account: connectedAccount, transaction: rawBytes, chain });
          const first = Array.isArray(outs) ? outs[0] : outs;
          const signedTx = first?.signedTransaction;
          if (!(signedTx instanceof Uint8Array)) throw new Error(`${wName} did not return signed bytes.`);
          return await broadcastSignedBytes(signedTx);
        }

        throw new Error(`${wName} does not support Solana transaction signing.`);
      },
      async signOnlyBase64(txB64) {
        if (!connectedAccount) {
          await this.connect();
        }
        const chain =
          (connectedAccount.chains || w.chains || []).find(
            (c) => c === "solana:mainnet" || String(c).startsWith("solana:")
          ) || "solana:mainnet";
        const signOnlyFeat = w.features?.["solana:signTransaction"];
        if (!signOnlyFeat) {
          throw new Error(`${wName} does not support partial signTransaction for gasless x402.`);
        }
        const rawBytes = base64ToBytes(txB64);
        const outs = await signOnlyFeat.signTransaction({ account: connectedAccount, transaction: rawBytes, chain });
        const first = Array.isArray(outs) ? outs[0] : outs;
        const signedTx = first?.signedTransaction;
        if (!(signedTx instanceof Uint8Array)) throw new Error(`${wName} did not return signed transaction bytes.`);
        return bytesToBase64(signedTx);
      },
      async disconnect() {
        try {
          await w.features?.["standard:disconnect"]?.disconnect();
        } catch (_e) {}
      },
    };
  }

  function makeLegacyAdapter(id, name, emoji, provider) {
    return {
      id,
      name,
      emoji,
      detected: true,
      kind: "legacy",
      async connect() {
        const resp = await provider.connect();
        const pk = resp?.publicKey?.toString?.() || provider.publicKey?.toString?.() || "";
        if (!pk) throw new Error(`No Solana public key returned by ${name}.`);
        return pk;
      },
      async signAndSendBase64(txB64) {
        const txObj = await deserializeAnySolanaTx(txB64);
        if (typeof provider.signAndSendTransaction === "function") {
          const res = await provider.signAndSendTransaction(txObj);
          const sig = res?.signature || (typeof res === "string" ? res : "");
          if (!sig) throw new Error(`${name} did not return a signature.`);
          return String(sig);
        }
        if (typeof provider.signTransaction === "function") {
          const signedObj = await provider.signTransaction(txObj);
          return await broadcastSignedBytes(signedObj.serialize());
        }
        throw new Error(`${name} does not support transaction signing.`);
      },
      async signOnlyBase64(txB64) {
        if (typeof provider.signTransaction !== "function") {
          throw new Error(`${name} does not support signTransaction for gasless x402.`);
        }
        const txObj = await deserializeAnySolanaTx(txB64);
        const signedObj = await provider.signTransaction(txObj);
        const ser =
          typeof signedObj?.serialize === "function"
            ? signedObj.serialize({ requireAllSignatures: false, verifySignatures: false })
            : null;
        if (!ser) throw new Error(`${name} did not return signed transaction bytes.`);
        return bytesToBase64(new Uint8Array(ser));
      },
      async disconnect() {
        try {
          await provider.disconnect?.();
        } catch (_e) {}
      },
    };
  }

  function getAvailableSolanaWallets() {
    const adapters = [];
    const seenNames = new Set();

    for (const w of standardWallets) {
      if (!isSolanaStandardWallet(w)) continue;
      const ad = makeStandardAdapter(w);
      seenNames.add(ad.name.toLowerCase());
      adapters.push(ad);
    }

    const legacyCandidates = [
      ["phantom", "Phantom", "👻", window.phantom?.solana || (window.solana?.isPhantom ? window.solana : null)],
      ["solflare", "Solflare", "☀️", window.solflare],
      ["backpack", "Backpack", "🎒", window.backpack?.solana || (window.xnft?.solana ? window.xnft.solana : null)],
      ["okx", "OKX Wallet", "⭕", window.okxwallet?.solana],
    ];
    for (const [id, name, emoji, prov] of legacyCandidates) {
      if (prov && !seenNames.has(name.toLowerCase())) {
        seenNames.add(name.toLowerCase());
        adapters.push(makeLegacyAdapter(id, name, emoji, prov));
      }
    }

    if (![...seenNames].some((n) => n.includes("metamask"))) {
      adapters.push({
        id: "metamask_placeholder",
        name: "MetaMask (Solana)",
        emoji: "🦊",
        detected: Boolean(window.ethereum),
        kind: "metamask_fallback",
        async connect() {
          await ensureMetaMaskSolanaBridge();
          const mmStd = standardWallets.find((w) => /metamask/i.test(String(w?.name || "")) && isSolanaStandardWallet(w));
          if (mmStd) {
            const ad = makeStandardAdapter(mmStd);
            const pk = await ad.connect();
            Object.assign(this, ad);
            return pk;
          }
          throw new Error(copyByLang({
            "zh-TW": "🦊 未偵測到 MetaMask Solana 帳戶：請確認電腦版 MetaMask 已更新至最新版（v12.18+），並喺 MetaMask 頂部點選帳號 →「Add account → Solana account」新增 Solana 地址後再試。",
            "zh-CN": "🦊 未检测到 MetaMask Solana 账户：请确认电脑版 MetaMask 已更新至最新版（v12.18+），并在 MetaMask 顶部点击账号 →「Add account → Solana account」新增 Solana 地址后再试。",
            en: "🦊 No MetaMask Solana account detected: make sure MetaMask Extension is updated (v12.18+), click the account selector at the top of MetaMask → 'Add account → Solana account', then retry.",
          }));
        },
        async signAndSendBase64() {
          throw new Error("MetaMask Solana is not connected yet.");
        },
        async signOnlyBase64() {
          throw new Error("MetaMask Solana is not connected yet.");
        },
        async disconnect() {},
      });
    }

    if (!seenNames.has("phantom")) {
      adapters.push({
        id: "phantom_deeplink",
        name: "Phantom",
        emoji: "👻",
        detected: false,
        kind: "deeplink",
        async connect() {
          window.location.href = buildPhantomDeepLink(activeTokenMint || "", currentDeepLinkExtra());
          return "";
        },
      });
    }

    return adapters;
  }

  function hasAnyDetectedWallet() {
    return getAvailableSolanaWallets().some((w) => w.detected);
  }

  function updateConnectedWalletBtn() {
    const btn = $("btn-connect-wallet");
    if (!btn) return;
    if (walletPubkey && activeWallet) {
      btn.textContent = `${activeWallet.emoji || "🔗"} ${walletPubkey.slice(0, 4)}...${walletPubkey.slice(-4)}`;
    } else {
      btn.textContent = uiStrings?.connect_wallet || "🔗 Connect Wallet";
    }
  }

  let pendingWalletResolver = null;

  function closeWalletPickerModal(resolved = null) {
    const modal = $("wallet-picker-modal");
    if (modal) modal.classList.add("hidden");
    if (pendingWalletResolver) {
      const res = pendingWalletResolver;
      pendingWalletResolver = null;
      res(resolved);
    }
  }

  async function renderWalletPickerOptions() {
    await ensureMetaMaskSolanaBridge();
    const listEl = $("wallet-options-list");
    const msgEl = $("wallet-picker-msg");
    const connBar = $("wallet-connected-bar");
    const connInfo = $("wallet-connected-info");
    const mobPills = $("wallet-mobile-pills");
    if (!listEl) return;

    if (msgEl) {
      msgEl.classList.add("hidden");
      msgEl.textContent = "";
    }
    if (connBar && connInfo) {
      if (walletPubkey && activeWallet) {
        connBar.classList.remove("hidden");
        connInfo.textContent = `${activeWallet.emoji} ${activeWallet.name} (${walletPubkey.slice(0, 6)}...${walletPubkey.slice(-4)})`;
      } else {
        connBar.classList.add("hidden");
      }
    }

    const wallets = getAvailableSolanaWallets();
    listEl.innerHTML = "";
    wallets.forEach((w) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "wallet-opt-btn";
      const tagHtml = w.detected
        ? `<span class="wallet-tag detected">${w.kind === "metamask_fallback" ? "Bridge Ready" : "Detected"}</span>`
        : `<span class="wallet-tag mobile">Mobile / Install</span>`;
      btn.innerHTML = `<span class="wallet-opt-left"><span>${esc(w.emoji)}</span><span>${esc(w.name)}</span></span>${tagHtml}`;
      btn.onclick = async () => {
        if (msgEl) msgEl.classList.add("hidden");
        btn.disabled = true;
        try {
          const pk = await w.connect();
          if (!pk) return;
          activeWallet = w;
          walletPubkey = pk;
          updateConnectedWalletBtn();
          closeWalletPickerModal({ wallet: activeWallet, pubkey: walletPubkey });
        } catch (err) {
          if (msgEl) {
            msgEl.classList.remove("hidden");
            msgEl.textContent = err?.message || String(err);
          }
        } finally {
          btn.disabled = false;
        }
      };
      listEl.appendChild(btn);
    });

    if (mobPills) {
      const extra = currentDeepLinkExtra();
      mobPills.innerHTML = `
        <a class="mini-pill" href="${esc(buildMetaMaskDeepLink(activeTokenMint || "", extra))}">🦊 MetaMask App</a>
        <a class="mini-pill" href="${esc(buildPhantomDeepLink(activeTokenMint || "", extra))}">👻 Phantom App</a>
        <a class="mini-pill" href="${esc(buildSolflareDeepLink(activeTokenMint || "", extra))}">☀️ Solflare App</a>
      `;
    }
  }

  function openWalletPickerModal() {
    const modal = $("wallet-picker-modal");
    if (!modal) return;
    modal.classList.remove("hidden");
    renderWalletPickerOptions();
  }

  async function ensureWalletConnected() {
    if (activeWallet && walletPubkey) {
      return { wallet: activeWallet, pubkey: walletPubkey };
    }
    return new Promise((resolve) => {
      pendingWalletResolver = resolve;
      openWalletPickerModal();
    });
  }

  function renderSpotlightChips(tokens, activeMint = "") {
    const chips = $("quick-chips");
    if (!chips) return;
    chips.innerHTML = "";
    (tokens || []).forEach((tok) => {
      const btn = document.createElement("span");
      btn.className =
        "chip btn-chip" +
        (tok.is_boosted ? " boosted-chip" : "") +
        (activeMint && tok.mint === activeMint ? " active-chip" : "");
      const volTag = Number(tok.volume_24h_usd || 0) >= 1000 ? ` · ${fmtUsd(tok.volume_24h_usd)}` : "";
      const prefix = tok.is_boosted ? "⚡ " : (tok.is_new_pool ? "🔥 " : "");
      btn.textContent = `${prefix}${tok.symbol}${volTag}`;
      btn.title = `${tok.name || tok.symbol} (${tok.mint})${tok.is_boosted ? " · Sponsored Verified Boost" : ""}`;
      btn.onclick = () => {
        $("token-input").value = tok.symbol;
        activeTokenMint = tok.mint;
        renderSpotlightChips(spotlightList, tok.mint);
        runQuickAudit(tok.mint, false);
      };
      chips.appendChild(btn);
    });
    const boostCta = document.createElement("span");
    boostCta.className = "chip btn-chip boost-cta-chip";
    boostCta.textContent = copyByLang({
      "zh-TW": "+ 🚀 置頂推廣 ($5)",
      "zh-CN": "+ 🚀 置顶推广 ($5)",
      ko: "+ 🚀 안전 코인 홍보 ($5)",
      en: "+ 🚀 Boost Safe Coin ($5)",
    });
    boostCta.onclick = () => openBoostModal(activeTokenMint || "");
    chips.appendChild(boostCta);
  }

  async function loadI18n(lang) {
    currentLang = lang;
    const res = await fetch(`/api/i18n?lang=${encodeURIComponent(lang)}`);
    uiStrings = await res.json();

    if (!walletPubkey) $("btn-connect-wallet").textContent = uiStrings.connect_wallet || "🔗 Connect Wallet";
    if ($("nav-alerts")) {
      $("nav-alerts").textContent = copyByLang({
        "zh-TW": "📢 警報頻道",
        "zh-CN": "📢 警报频道",
        ko: "📢 알림 채널",
        en: "📢 Alerts",
      });
    }
    if ($("nav-bot")) {
      $("nav-bot").textContent = copyByLang({
        "zh-TW": "🤖 查幣 Bot",
        "zh-CN": "🤖 查币 Bot",
        ko: "🤖 점검 봇",
        en: "🤖 Bot",
      });
    }
    if ($("btn-open-boost-modal")) {
      $("btn-open-boost-modal").textContent = copyByLang({
        "zh-TW": "🚀 推廣",
        "zh-CN": "🚀 推广",
        ko: "🚀 홍보",
        en: "🚀 Boost",
      });
    }
    if ($("btn-open-api-modal")) {
      $("btn-open-api-modal").textContent = copyByLang({
        "zh-TW": "🔑 API / x402",
        "zh-CN": "🔑 API / x402",
        ko: "🔑 API / x402",
        en: "🔑 API / x402",
      });
    }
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
    const lpLockedPct = Number(data.lp_locked_pct || 0);
    const lpExclText = copyByLang({
      "zh-TW": `已扣 ${lpLockedPct.toFixed(0)}% LP`,
      "zh-CN": `已扣 ${lpLockedPct.toFixed(0)}% LP`,
      ko: `LP ${lpLockedPct.toFixed(0)}% 제외`,
      en: `excl. ${lpLockedPct.toFixed(0)}% LP`,
    });
    const whalesTxt = data.top10_whales_pct == null
      ? (dq.whales_verified ? "N/A" : unvLbl)
      : (lpLockedPct >= 1 ? `${data.top10_whales_pct}% (${lpExclText})` : `${data.top10_whales_pct}%`);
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
    const shareXBtnLbl = copyByLang({
      "zh-TW": "𝕏 複製 X 回覆卡",
      "zh-CN": "𝕏 复制 X 回复卡",
      ko: "𝕏 X 답글 카드 복사",
      en: "𝕏 Copy X Card",
    });
    const shareBtnLbl = copyByLang({
      "zh-TW": "📋 複製 TG 防伏卡",
      "zh-CN": "📋 复制 TG 防坑卡",
      ko: "📋 TG 리포트 복사",
      en: uiStrings?.btn_share_report || "📋 Copy TG Card",
    });

    function xWeightedLen(str) {
      let total = 0;
      for (const ch of String(str || "")) {
        const cp = ch.codePointAt(0) || 0;
        total += cp <= 0x024f ? 1 : 2;
      }
      return total;
    }

    function shortFlagHeadline(rawFlag) {
      let s = String(rawFlag || "").replace(/^[⚠️🚨✅\s]+/, "").trim();
      s = s.split(/[（(。]| — /)[0].replace(/\.$/, "").trim();
      if (xWeightedLen(s) <= 46) return s;
      let acc = "";
      for (const ch of s) {
        if (xWeightedLen(acc + ch) > 44) break;
        acc += ch;
      }
      if (/\s/.test(acc) && /[A-Za-z]$/.test(acc)) {
        const lastSpace = acc.lastIndexOf(" ");
        if (lastSpace >= 16) acc = acc.slice(0, lastSpace);
      }
      return acc.trim() + "…";
    }

    function buildShareCtx() {
      const emoji = guard === "ALLOW" ? "🟢" : (guard === "WARN" ? "⚠️" : "🚨");
      const shortVerdict = copyByLang({
        "zh-TW": guard === "ALLOW" ? "暫無高危" : (guard === "WARN" ? "中度留意" : "高危勿衝"),
        "zh-CN": guard === "ALLOW" ? "暂无高危" : (guard === "WARN" ? "中度留意" : "高危勿冲"),
        ko: guard === "ALLOW" ? "안전" : (guard === "WARN" ? "주의" : "고위험"),
        en: guard,
      });
      const priceRaw = dq.market_verified ? fmtPrice(data.price_usd) : unvLbl;
      const tvlRaw = dq.market_verified ? fmtUsd(data.tvl_usd) : unvLbl;
      const volRaw = dq.market_verified ? fmtUsd(data.volume_24h_usd) : unvLbl;
      const mintShort = !dq.mint_verified ? "N/A" : (data.mint_authority ? "⚠️" : "✅");
      const freezeShort = !dq.mint_verified ? "N/A" : (data.freeze_authority ? "⚠️" : "✅");
      const whalesShort = data.top10_whales_pct == null
        ? (dq.whales_verified ? "N/A" : "Unv.")
        : `${data.top10_whales_pct}%`;
      const slipShort = data.est_exit_slippage_bps == null ? "N/A" : `${(Number(data.est_exit_slippage_bps) / 100).toFixed(2)}%`;
      const flagsList = Array.isArray(data.localized_flags) ? data.localized_flags : [];
      const canonObj = data.canonical_token && data.canonical_token.mint ? data.canonical_token : null;
      const headlineNote = canonObj
        ? copyByLang({
            "zh-TW": `疑似同名仿盤(正牌24h量${fmtUsd(canonObj.volume_24h_usd)})`,
            "zh-CN": `疑似同名仿盘(正牌24h量${fmtUsd(canonObj.volume_24h_usd)})`,
            ko: `동명 사칭 주의(정품 24h ${fmtUsd(canonObj.volume_24h_usd)})`,
            en: `Copycat ticker (real 24h vol ${fmtUsd(canonObj.volume_24h_usd)})`,
          })
        : (flagsList.length
            ? shortFlagHeadline(flagsList[0])
            : copyByLang({
                "zh-TW": "無沒收/隱藏稅/增發陷阱",
                "zh-CN": "无没收/隐藏税/增发陷阱",
                ko: "회수/숨은세금/민트 위험 없음",
                en: "No critical seizure/tax/mint traps",
              }));
      const langPrefix = currentLang === "en" ? "" : `/${currentLang}`;
      const shareUrl = `${window.location.origin}${langPrefix}?token=${encodeURIComponent(data.mint)}`;
      return {
        emoji, shortVerdict, priceRaw, tvlRaw, volRaw,
        mintShort, freezeShort, whalesShort, slipShort,
        flagsList, headlineNote, shareUrl,
      };
    }

    function buildXSafetyCard() {
      const c = buildShareCtx();
      const renderX = (symDisp, noteDisp, sep) => {
        const symClean = String(symDisp || "TOKEN").trim().replace(/^\$+/, "") || "TOKEN";
        if (currentLang === "zh-TW") {
          return [
            `${c.emoji} $${symClean}｜Solana 鏈上體檢 ${data.safety_score}/100 [${c.shortVerdict}]`,
            "",
            `💧 池深 ${c.tvlRaw}${sep}24h 量 ${c.volRaw}`,
            `🔐 增發 ${c.mintShort}${sep}凍結 ${c.freezeShort}`,
            `🐋 前10持倉 ${c.whalesShort}${sep}$5K滑點 ${c.slipShort}`,
            `📌 ${noteDisp}`,
            "",
            `CA: ${data.mint}`,
            `🤖 TG 搜 AlphaGateSol_bot · 直連見 Bio · NFA`,
          ].join("\n");
        }
        if (currentLang === "zh-CN") {
          return [
            `${c.emoji} $${symClean}｜Solana 链上体检 ${data.safety_score}/100 [${c.shortVerdict}]`,
            "",
            `💧 池深 ${c.tvlRaw}${sep}24h 量 ${c.volRaw}`,
            `🔐 增发 ${c.mintShort}${sep}冻结 ${c.freezeShort}`,
            `🐋 前10持仓 ${c.whalesShort}${sep}$5K滑点 ${c.slipShort}`,
            `📌 ${noteDisp}`,
            "",
            `CA: ${data.mint}`,
            `🤖 TG 搜 AlphaGateSol_bot · 直连见 Bio · NFA`,
          ].join("\n");
        }
        if (currentLang === "ko") {
          return [
            `${c.emoji} $${symClean}｜Solana 온체인 점검 ${data.safety_score}/100 [${c.shortVerdict}]`,
            "",
            `💧 유동성 ${c.tvlRaw}${sep}24h 거래 ${c.volRaw}`,
            `🔐 민트 ${c.mintShort}${sep}동결 ${c.freezeShort}`,
            `🐋 상위10 ${c.whalesShort}${sep}$5K 슬리피지 ${c.slipShort}`,
            `📌 ${noteDisp}`,
            "",
            `CA: ${data.mint}`,
            `🤖 TG 검색 AlphaGateSol_bot · 링크 Bio · NFA`,
          ].join("\n");
        }
        return [
          `${c.emoji} $${symClean} | Solana On-Chain Audit ${data.safety_score}/100 [${c.shortVerdict}]`,
          "",
          `💧 TVL ${c.tvlRaw}${sep}24h Vol ${c.volRaw}`,
          `🔐 Mint ${c.mintShort}${sep}Freeze ${c.freezeShort}`,
          `🐋 Top-10 ${c.whalesShort}${sep}$5K Slip ${c.slipShort}`,
          `📌 ${noteDisp}`,
          "",
          `CA: ${data.mint}`,
          `🤖 TG: AlphaGateSol_bot · Links in Bio · NFA`,
        ].join("\n");
      };

      const rawSym = String(data.symbol || "TOKEN");
      let out = renderX(rawSym, c.headlineNote, "  ·  ");
      if (xWeightedLen(out) > 274) out = renderX(rawSym.slice(0, 12), c.headlineNote, " · ");
      if (xWeightedLen(out) > 274) out = renderX(rawSym.slice(0, 10), c.headlineNote.slice(0, 14), " · ");
      if (xWeightedLen(out) > 274) out = renderX(rawSym.slice(0, 8), c.shortVerdict, " · ");
      return out;
    }

    function buildTgSafetyCard() {
      const c = buildShareCtx();
      let heliusLine = "";
      try {
        const cachedDosRaw = sessionStorage.getItem(`ag_dossier:${data.mint}`);
        if (cachedDosRaw) {
          const dos = JSON.parse(cachedDosRaw);
          if (dos && dos.top1_whale_pct != null) {
            heliusLine = copyByLang({
              "zh-TW": `• 淨莊家 (去 LP)：Top-1 ${dos.top1_whale_pct}% · Top-3 ${dos.top3_whales_pct ?? "--"}%`,
              "zh-CN": `• 净庄家 (去 LP)：Top-1 ${dos.top1_whale_pct}% · Top-3 ${dos.top3_whales_pct ?? "--"}%`,
              ko: `• 순수 고래 (LP 제외): Top-1 ${dos.top1_whale_pct}% · Top-3 ${dos.top3_whales_pct ?? "--"}%`,
              en: `• Non-LP EOA Whales: Top-1 ${dos.top1_whale_pct}% · Top-3 ${dos.top3_whales_pct ?? "--"}%`,
            });
          }
        }
      } catch (_e) {}

      const flagsSectionTitle = c.flagsList.length
        ? copyByLang({
            "zh-TW": "⚠️ 風險提示：",
            "zh-CN": "⚠️ 风险提示：",
            ko: "⚠️ 위험 플래그:",
            en: "⚠️ Risk Flags:",
          })
        : copyByLang({
            "zh-TW": "✅ 風險檢查：未見 Token-2022 沒收／隱藏稅／增發陷阱",
            "zh-CN": "✅ 风险检查：未见 Token-2022 没收／隐藏税／增发陷阱",
            ko: "✅ 위험 점검: 치명적 토큰 함정 미감지",
            en: "✅ Trap Check: No critical Token-2022 seizure, tax, or mint traps",
          });
      const flagsBullets = c.flagsList.length
        ? "\n" + c.flagsList.slice(0, 3).map((f) => `• ${String(f).replace(/^[⚠️🚨\s]+/, "").trim()}`).join("\n")
        : "";
      const canonObj = data.canonical_token && data.canonical_token.mint ? data.canonical_token : null;
      const canonLines = canonObj
        ? [
            copyByLang({
              "zh-TW": `🚨 正牌 $${canonObj.symbol} 對照：池深 ${fmtUsd(canonObj.tvl_usd)} · 24h 量 ${fmtUsd(canonObj.volume_24h_usd)}\n正牌 CA：${canonObj.mint}`,
              "zh-CN": `🚨 正牌 $${canonObj.symbol} 对照：池深 ${fmtUsd(canonObj.tvl_usd)} · 24h 量 ${fmtUsd(canonObj.volume_24h_usd)}\n正牌 CA：${canonObj.mint}`,
              ko: `🚨 정품 $${canonObj.symbol} 비교: TVL ${fmtUsd(canonObj.tvl_usd)} · 24h ${fmtUsd(canonObj.volume_24h_usd)}\n정품 CA: ${canonObj.mint}`,
              en: `🚨 Real $${canonObj.symbol}: TVL ${fmtUsd(canonObj.tvl_usd)} · 24h Vol ${fmtUsd(canonObj.volume_24h_usd)}\nReal CA: ${canonObj.mint}`,
            }),
          ]
        : [];
      const permLines = heliusLine ? [heliusLine] : [];

      if (currentLang === "zh-TW") {
        return [
          `${c.emoji} $${data.symbol} (${data.name}) — Solana 鏈上防伏體檢`,
          "━━━━━━━━━━━━━━━━━━",
          `🛡 安全評分：${data.safety_score} / 100 【${verdictText}】`,
          `🏷 合約標準：${programTxt}`,
          "",
          "📊 市場與流動池",
          `• 當前價格：${c.priceRaw}`,
          `• 資金池深：${c.tvlRaw}  ·  24h 成交：${c.volRaw}`,
          `• 刷量檢測：${washStatus}  ·  $5K 滑點：${slipTxt}`,
          "",
          "🔐 權限與莊家持倉",
          `• 增發權限 (Mint)：${mintStatus}`,
          `• 凍結權限 (Freeze)：${freezeStatus}`,
          `• 前 10 大持倉：${whalesTxt}`,
          ...permLines,
          "",
          `${flagsSectionTitle}${flagsBullets}`,
          ...canonLines,
          "",
          "📋 合約地址 (CA)：",
          `${data.mint}`,
          "━━━━━━━━━━━━━━━━━━",
          "⚡ 免費完整體檢 + 一鍵安全買賣：",
          c.shareUrl,
          "🤖 TG 貼 CA 秒查：@AlphaGateSol_bot  ·  NFA / DYOR",
        ].join("\n");
      }
      if (currentLang === "zh-CN") {
        return [
          `${c.emoji} $${data.symbol} (${data.name}) — Solana 链上防坑体检`,
          "━━━━━━━━━━━━━━━━━━",
          `🛡 安全评分：${data.safety_score} / 100 【${verdictText}】`,
          `🏷 合约标准：${programTxt}`,
          "",
          "📊 市场与流动池",
          `• 当前价格：${c.priceRaw}`,
          `• 资金池深：${c.tvlRaw}  ·  24h 成交：${c.volRaw}`,
          `• 刷量检测：${washStatus}  ·  $5K 滑点：${slipTxt}`,
          "",
          "🔐 权限与庄家持仓",
          `• 增发权限 (Mint)：${mintStatus}`,
          `• 冻结权限 (Freeze)：${freezeStatus}`,
          `• 前 10 大持仓：${whalesTxt}`,
          ...permLines,
          "",
          `${flagsSectionTitle}${flagsBullets}`,
          ...canonLines,
          "",
          "📋 合约地址 (CA)：",
          `${data.mint}`,
          "━━━━━━━━━━━━━━━━━━",
          "⚡ 免费完整体检 + 一键安全买卖：",
          c.shareUrl,
          "🤖 TG 贴 CA 秒查：@AlphaGateSol_bot  ·  NFA / DYOR",
        ].join("\n");
      }
      if (currentLang === "ko") {
        return [
          `${c.emoji} $${data.symbol} (${data.name}) — Solana 온체인 안전 리포트`,
          "━━━━━━━━━━━━━━━━━━",
          `🛡 안전 점수: ${data.safety_score} / 100 [${verdictText}]`,
          `🏷 토큰 표준: ${programTxt}`,
          "",
          "📊 시장 및 유동성",
          `• 현재 가격: ${c.priceRaw}`,
          `• 유동성(TVL): ${c.tvlRaw}  ·  24h 거래량: ${c.volRaw}`,
          `• 워시 거래: ${washStatus}  ·  $5K 슬리피지: ${slipTxt}`,
          "",
          "🔐 권한 및 고래 집중도",
          `• 민트 권한: ${mintStatus}`,
          `• 동결 권한: ${freezeStatus}`,
          `• 상위 10 보유: ${whalesTxt}`,
          ...permLines,
          "",
          `${flagsSectionTitle}${flagsBullets}`,
          ...canonLines,
          "",
          "📋 컨트랙트 주소 (CA):",
          `${data.mint}`,
          "━━━━━━━━━━━━━━━━━━",
          "⚡ 무료 전체 점검 + 원클릭 안전 스왑:",
          c.shareUrl,
          "🤖 TG 봇 즉시 조회: @AlphaGateSol_bot  ·  NFA / DYOR",
        ].join("\n");
      }
      return [
        `${c.emoji} $${data.symbol} (${data.name}) — Solana On-Chain Safety Card`,
        "━━━━━━━━━━━━━━━━━━",
        `🛡 Safety Score: ${data.safety_score} / 100 [${verdictText}]`,
        `🏷 Token Program: ${programTxt}`,
        "",
        "📊 Market & Liquidity",
        `• Price: ${c.priceRaw}`,
        `• Pool TVL: ${c.tvlRaw}  ·  24h Vol: ${c.volRaw}`,
        `• Wash Volume: ${washStatus}  ·  $5K Exit Slip: ${slipTxt}`,
        "",
        "🔐 Authorities & Whales",
        `• Mint Authority: ${mintStatus}`,
        `• Freeze Authority: ${freezeStatus}`,
        `• Top-10 Whales: ${whalesTxt}`,
        ...permLines,
        "",
        `${flagsSectionTitle}${flagsBullets}`,
        "",
        "📋 Contract Address (CA):",
        `${data.mint}`,
        "━━━━━━━━━━━━━━━━━━",
        "⚡ Free Full Check + 1-Click Safe Swap:",
        c.shareUrl,
        "🤖 Paste CA in TG: @AlphaGateSol_bot  ·  NFA / DYOR",
      ].join("\n");
    }

    const defaultSide = (params.get("side") === "SELL" || (isBlocked && !isNonTransferable)) ? "SELL" : "BUY";
    const defaultCur = String(data.symbol || "").toUpperCase() === "SOL" ? "USDC" : "SOL";
    const defaultSlip = Number(data.tvl_usd || 0) < 200000 ? 250 : 100;

    const unlockUsdc = Number(data.unlock_x402_price_usdc || 0.02).toFixed(2);
    const unlockSol = Number(data.unlock_x402_price_sol || 0.0004).toFixed(4);
    const top10Num = data.top10_whales_pct != null ? Number(data.top10_whales_pct) : null;
    const lpLockNum = Number(data.lp_locked_pct || 0);
    const riskCnt = Array.isArray(data.risk_flag_keys) ? data.risk_flag_keys.length : 0;
    const hasHighWhaleOrFlags = (top10Num != null && top10Num >= 25) || riskCnt > 0 || guard !== "ALLOW";
    const dossierTitle = copyByLang({
      "zh-TW": "🔒 Helius 莊家老鼠倉溯源 & 四級賣出實測表",
      "zh-CN": "🔒 Helius 庄家老鼠仓溯源 & 四级卖出实测表",
      ko: "🔒 Helius 세력/번들 지갑 추적 & 4단계 매도 견적표",
      vi: "🔒 Truy vết ví đội lái Helius & Bảng báo giá bán 4 mức",
      en: "🔒 Helius Insider Bundle Forensics & 4-Tier Exit Ladder",
    });
    const dossierSub = hasHighWhaleOrFlags
      ? copyByLang({
          "zh-TW": `🕵️ ${top10Num != null ? `剔除 LP${lpLockNum >= 1 ? ` (${lpLockNum.toFixed(0)}%)` : ""} 後前十大真實持倉佔 ${top10Num.toFixed(1)}%` : "偵測到潛在風險訊號"}${riskCnt > 0 ? ` · ${riskCnt} 項鏈上警示` : ""} — 花 $${unlockUsdc}（PayAI 免 SOL Gas）即睇邊幾個係新錢包 (<48h) / 同源母錢包老鼠倉 ＋ 實測賣 $500–$10K 實收金額。`,
          "zh-CN": `🕵️ ${top10Num != null ? `剔除 LP${lpLockNum >= 1 ? ` (${lpLockNum.toFixed(0)}%)` : ""} 后前十大真实持仓占 ${top10Num.toFixed(1)}%` : "检测到潜在风险信号"}${riskCnt > 0 ? ` · ${riskCnt} 项链上警示` : ""} — 花 $${unlockUsdc}（PayAI 免 SOL Gas）即看哪几个是新钱包 (<48h) / 同源母钱包老鼠仓 ＋ 实测卖 $500–$10K 实收金额。`,
          ko: `🕵️ ${top10Num != null ? `LP 제외 상위 10개 지갑 보유 비중 ${top10Num.toFixed(1)}%` : "리스크 플래그 감지"} — $${unlockUsdc} (PayAI 가스비 0)로 신규 지갑(<48h)·동일 모지갑 번들 및 $500–$10K 실매도 수령액을 확인하세요.`,
          en: `🕵️ ${top10Num != null ? `Non-LP Top-10 whales hold ${top10Num.toFixed(1)}%` : "Risk flags detected"}${riskCnt > 0 ? ` (${riskCnt} flag${riskCnt > 1 ? "s" : ""})` : ""} — unlock for $${unlockUsdc} (0 SOL gas via PayAI) to expose fresh (<48h) wallets, shared-funder insider bundles & live Jupiter $500–$10K net exit quotes.`,
        })
      : copyByLang({
          "zh-TW": `🔍 想落大注前再確認？花 $${unlockUsdc}（PayAI 免 SOL Gas）查清前十大持倉係咪同源母錢包分倉，並實測即時賣出 $500 / $2K / $5K / $10K 實收淨額。`,
          "zh-CN": `🔍 想重仓前再确认？花 $${unlockUsdc}（PayAI 免 SOL Gas）查清前十大持仓是否同源母钱包分仓，并实测即时卖出 $500 / $2K / $5K / $10K 实收净额。`,
          ko: `🔍 대량 매수 전 최종 점검: $${unlockUsdc} (PayAI 가스비 0)로 상위 보유자 동일 자금원 번들 여부와 $500~$10K 실매도 수령액을 확인하세요.`,
          en: `🔍 Sizing up a trade? Unlock for $${unlockUsdc} (0 SOL gas via PayAI) to verify if Top-10 wallets share a hidden funder + live Jupiter $500 / $2K / $5K / $10K net exit ladder.`,
        });
    const burnerCnt = Number(data.burner_whale_count || 0);
    const burnerTeaseZh = burnerCnt > 0 ? `偵測到 ${burnerCnt} 個低餘額分倉錢包` : (top10Num != null ? `真實大戶佔比 ${top10Num.toFixed(1)}%` : "Top-10 持倉");
    const burnerTeaseEn = burnerCnt > 0 ? `${burnerCnt} low-SOL burner wallets detected` : (top10Num != null ? `Non-LP Top-10: ${top10Num.toFixed(1)}%` : "Top-10 EOA");
    const dossierPreviewLine = copyByLang({
      "zh-TW": `🕵️ ${burnerTeaseZh} · 母錢包溯源 <span class="blur-tag">████←████</span> · 實測賣 $2K→<span class="blur-tag">$█,███</span> | 賣 $10K→<span class="blur-tag">$█,███</span>`,
      "zh-CN": `🕵️ ${burnerTeaseZh} · 母钱包溯源 <span class="blur-tag">████←████</span> · 实测卖 $2K→<span class="blur-tag">$█,███</span> | 卖 $10K→<span class="blur-tag">$█,███</span>`,
      en: `🕵️ ${burnerTeaseEn} · Funder trace <span class="blur-tag">████←████</span> · Live Sell $2K→<span class="blur-tag">$█,███</span> | $10K→<span class="blur-tag">$█,███</span>`,
    });
    const unlockSolBtnLbl = copyByLang({
      "zh-TW": `👻 用 SOL 解鎖 (~${unlockSol} SOL)`,
      "zh-CN": `👻 用 SOL 解锁 (~${unlockSol} SOL)`,
      ko: `👻 SOL 잠금해제 (~${unlockSol} SOL)`,
      en: `👻 Unlock with SOL (~${unlockSol} SOL)`,
    });
    const unlockUsdcBtnLbl = copyByLang({
      "zh-TW": `⚡ 一鍵免 Gas 解鎖 ($${unlockUsdc} USDC · 0 SOL Gas)`,
      "zh-CN": `⚡ 一键免 Gas 解锁 ($${unlockUsdc} USDC · 0 SOL Gas)`,
      ko: `⚡ 가스비 0 원클릭 해제 ($${unlockUsdc} USDC)`,
      en: `⚡ 1-Click Unlock ($${unlockUsdc} USDC · 0 SOL Gas)`,
    });
    const hasDetectedExtForUnlock = hasAnyDetectedWallet();
    const unlockUsdcBtnClass = hasDetectedExtForUnlock ? "btn primary small" : "btn secondary small";
    const mobileUnlockBarHtml = !hasDetectedExtForUnlock
      ? `
        <div class="swap-pills" style="margin-top:8px">
          <a class="btn primary small" href="${esc(buildPhantomDeepLink(data.mint, "unlock=1"))}">👻 ${esc(copyByLang({ "zh-TW": `打開 Phantom App 免 Gas 解鎖 ($${unlockUsdc})`, "zh-CN": `打开 Phantom App 免 Gas 解锁 ($${unlockUsdc})`, en: `Open in Phantom to Unlock ($${unlockUsdc} · 0 Gas)` }))}</a>
          <a class="btn secondary small" href="${esc(buildSolflareDeepLink(data.mint, "unlock=1"))}">☀️ Solflare App</a>
        </div>
      `
      : "";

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
    const blueChipLbl = copyByLang({ "zh-TW": "老牌藍籌", "zh-CN": "老牌蓝筹", ko: "대형 블루칩", en: "Blue-chip" });
    const onchainVerLbl = copyByLang({ "zh-TW": "鏈上已驗證", "zh-CN": "链上已验证", ko: "온체인 검증", en: "On-chain verified" });
    const checkCtaLbl = copyByLang({ "zh-TW": "🔎 體檢 →", "zh-CN": "🔎 体检 →", ko: "🔎 점검 →", en: "🔎 Check →" });
    const safeAltHtml = alts.length
      ? `
        <div class="safe-alt-box${guard !== "ALLOW" ? " from-trap" : ""}">
          <div class="safe-alt-title">${esc(altHeader)}</div>
          <div class="safe-alt-grid" id="safe-alt-grid">
            ${alts.map((a) => `
              <button type="button" class="safe-alt-item" data-alt-mint="${esc(a.mint)}" data-alt-sym="${esc(a.symbol)}">
                <div class="safe-alt-top">
                  <span>${a.verification === "blue_chip" ? "🏛" : "✅"} $${esc(a.symbol)}</span>
                  <span class="safe-alt-cta">${esc(checkCtaLbl)}</span>
                </div>
                <div class="muted" style="font-size:0.76rem">${a.verification === "blue_chip" ? esc(blueChipLbl) : `${esc(onchainVerLbl)} · ${esc(a.est_safety_score)}/100`}${a.tvl_usd != null ? ` · TVL ${fmtUsd(a.tvl_usd)}` : ""}</div>
              </button>
            `).join("")}
          </div>
        </div>
      `
      : "";

    const canon = data.canonical_token && data.canonical_token.mint ? data.canonical_token : null;
    const copycatBanner = canon
      ? `
        <div class="sub-card" id="copycat-alert-banner" style="border-color:rgba(239,68,68,0.75);background:rgba(127,29,29,0.25);margin-bottom:12px;padding:12px 14px">
          <div style="font-weight:800;color:#fecaca;margin-bottom:4px">${esc(copyByLang({
            "zh-TW": `🚨 疑似同名仿盤／蹭熱度假幣！正牌 $${canon.symbol} 成交量高出數十倍`,
            "zh-CN": `🚨 疑似同名仿盘／蹭热度假币！正牌 $${canon.symbol} 成交量高出数十倍`,
            ko: `🚨 동명 사칭/모방 코인 주의! 정품 $${canon.symbol} 유동성이 훨씬 큽니다`,
            en: `🚨 Suspected Copycat Ticker! A much larger canonical $${canon.symbol} pool exists`,
          }))}</div>
          <div style="font-size:0.82rem;color:#fca5a5;margin-bottom:8px">
            ${esc(copyByLang({
              "zh-TW": `正牌 $${canon.symbol}：池深 ${fmtUsd(canon.tvl_usd)} · 24h 成交 ${fmtUsd(canon.volume_24h_usd)} · CA ${String(canon.mint).slice(0, 6)}...${String(canon.mint).slice(-4)}`,
              "zh-CN": `正牌 $${canon.symbol}：池深 ${fmtUsd(canon.tvl_usd)} · 24h 成交 ${fmtUsd(canon.volume_24h_usd)} · CA ${String(canon.mint).slice(0, 6)}...${String(canon.mint).slice(-4)}`,
              ko: `정품 $${canon.symbol}: TVL ${fmtUsd(canon.tvl_usd)} · 24h 거래량 ${fmtUsd(canon.volume_24h_usd)} · CA ${String(canon.mint).slice(0, 6)}...${String(canon.mint).slice(-4)}`,
              en: `Canonical $${canon.symbol}: TVL ${fmtUsd(canon.tvl_usd)} · 24h Vol ${fmtUsd(canon.volume_24h_usd)} · CA ${String(canon.mint).slice(0, 6)}...${String(canon.mint).slice(-4)}`,
            }))}
          </div>
          <button type="button" class="btn primary small" id="btn-switch-canonical">🔎 ${esc(copyByLang({
            "zh-TW": `一鍵切換查看正牌 $${canon.symbol} →`,
            "zh-CN": `一键切换查看正牌 $${canon.symbol} →`,
            ko: `정품 $${canon.symbol} 리포트 바로 보기 →`,
            en: `View Real Canonical $${canon.symbol} →`,
          }))}</button>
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
            <div class="share-btn-group">
              <button class="btn x-card-btn small" id="btn-share-x" type="button">${esc(shareXBtnLbl)}</button>
              <button class="btn secondary small" id="btn-share-card" type="button">${esc(shareBtnLbl)}</button>
            </div>
          </div>
          <div id="share-card-preview" class="share-preview-box hidden"></div>

          ${copycatBanner}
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
            <div class="blur-preview">${dossierPreviewLine}</div>
            <div class="dossier-actions">
              <button class="${unlockUsdcBtnClass}" id="btn-unlock-usdc" type="button">${esc(unlockUsdcBtnLbl)}</button>
              <button class="btn secondary small" id="btn-unlock-sol" type="button">${esc(unlockSolBtnLbl)}</button>
            </div>
            ${mobileUnlockBarHtml}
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

    // 1-Click Switch to Canonical Original Token
    if ($("btn-switch-canonical") && canon) {
      $("btn-switch-canonical").onclick = () => {
        $("token-input").value = canon.mint;
        activeTokenMint = canon.mint;
        renderSpotlightChips(spotlightList, canon.mint);
        runQuickAudit(canon.mint, false);
        window.scrollTo({ top: 0, behavior: "smooth" });
      };
    }

    // 1-Click Copy Mint
    $("btn-copy-mint").onclick = async (ev) => {
      try {
        await navigator.clipboard.writeText(data.mint);
        const orig = ev.target.textContent;
        ev.target.textContent = "✅ Copied";
        setTimeout(() => { ev.target.textContent = orig; }, 1400);
      } catch (_e) {}
    };

    async function copyTextWithFallback(txt) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(txt);
          return true;
        }
      } catch (_e) {}
      try {
        const ta = document.createElement("textarea");
        ta.value = txt;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand("copy");
        document.body.removeChild(ta);
        return ok;
      } catch (_e) {
        return false;
      }
    }

    async function openSharePreview(mode) {
      const boxEl = $("share-card-preview");
      if (!boxEl) return;
      const isX = mode === "x";
      const cardText = isX ? buildXSafetyCard() : buildTgSafetyCard();
      await copyTextWithFallback(cardText);

      const wLen = xWeightedLen(cardText);
      const badgeTxt = isX
        ? copyByLang({
            "zh-TW": `✅ 已複製 X 回覆卡（${wLen}/280 字元 · 零外鏈免降權）`,
            "zh-CN": `✅ 已复制 X 回复卡（${wLen}/280 字符 · 零外链免降权）`,
            ko: `✅ X 답글 카드 복사됨 (${wLen}/280자 · 외부링크 없음)`,
            en: `✅ Copied X Card (${wLen}/280 weighted chars · zero URLs)`,
          })
        : copyByLang({
            "zh-TW": "✅ 已複製 Telegram / Discord 詳細防伏卡",
            "zh-CN": "✅ 已复制 Telegram / Discord 详细防坑卡",
            ko: "✅ Telegram / Discord 상세 리포트 복사됨",
            en: "✅ Copied Telegram / Discord Detailed Safety Card",
          });
      const lineCount = Math.min(18, Math.max(8, cardText.split("\n").length + 1));
      boxEl.classList.remove("hidden");
      boxEl.innerHTML = `
        <div class="share-preview-head">
          <span class="share-preview-badge">${esc(badgeTxt)}</span>
          <div class="swap-pills">
            <button class="mini-pill${isX ? " active" : ""}" id="btn-prev-x" type="button">𝕏 X</button>
            <button class="mini-pill${!isX ? " active" : ""}" id="btn-prev-tg" type="button">📋 TG</button>
            <button class="mini-pill" id="btn-prev-recopy" type="button">📋 ${esc(copyByLang({ "zh-TW": "再複製", "zh-CN": "再复制", ko: "다시 복사", en: "Copy" }))}</button>
            <button class="mini-pill" id="btn-prev-close" type="button">✕</button>
          </div>
        </div>
        <textarea id="share-preview-textarea" class="share-preview-text" rows="${lineCount}" spellcheck="false"></textarea>
      `;
      const taEl = $("share-preview-textarea");
      if (taEl) taEl.value = cardText;
      if ($("btn-prev-x")) $("btn-prev-x").onclick = () => openSharePreview("x");
      if ($("btn-prev-tg")) $("btn-prev-tg").onclick = () => openSharePreview("tg");
      if ($("btn-prev-close")) $("btn-prev-close").onclick = () => boxEl.classList.add("hidden");
      if ($("btn-prev-recopy")) {
        $("btn-prev-recopy").onclick = async (ev) => {
          const val = $("share-preview-textarea")?.value || cardText;
          await copyTextWithFallback(val);
          const orig = ev.target.textContent;
          ev.target.textContent = "✅";
          setTimeout(() => { ev.target.textContent = orig; }, 1200);
        };
      }
    }

    // 1-Click Viral Share Cards for X (zero-URL) & TG/Discord (detailed)
    if ($("btn-share-x")) {
      $("btn-share-x").onclick = async (ev) => {
        await openSharePreview("x");
        ev.target.textContent = "✅ X Copied!";
        setTimeout(() => { ev.target.textContent = shareXBtnLbl; }, 1800);
      };
    }
    $("btn-share-card").onclick = async (ev) => {
      await openSharePreview("tg");
      ev.target.textContent = uiStrings?.copied_toast || "✅ Copied!";
      setTimeout(() => { ev.target.textContent = shareBtnLbl; }, 1800);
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
      const foren = dos.insider_forensics || {};
      const bundleBanner = foren.shared_funder_detected
        ? `<div class="sub-card" style="border-color:rgba(239,68,68,0.6);margin:8px 0;padding:10px 12px;font-size:0.8rem;color:#fecaca">🚨 <strong>Shared-Funder Insider Bundle Detected:</strong> ${(foren.shared_funders || []).map((sf) => `${esc(sf.funded_holder_count)} top wallets funded by <code>${esc(String(sf.funder_wallet || "").slice(0, 6))}...${esc(String(sf.funder_wallet || "").slice(-4))}</code>`).join(" · ")}</div>`
        : "";
      const whaleRows = whales.length
        ? `
          <table style="margin-top:10px">
            <thead><tr><th>#</th><th>Entity / Tag</th><th>Owner / Account</th><th>SOL / Funder</th><th>% Supply</th></tr></thead>
            <tbody>
              ${whales.map((w) => {
                const dispAddr = String(w.owner_wallet || w.address || "");
                const tagCls = w.is_lp_or_program ? "lp" : (w.shared_funder_cluster ? "bundle" : (w.is_low_sol_burner ? "burner" : (w.is_fresh_wallet ? "fresh" : "")));
                const tagLbl = w.entity_label || (w.is_lp_or_program ? "LP / Vault" : "EOA Wallet");
                const solInfo = w.owner_sol_balance != null ? `${Number(w.owner_sol_balance).toFixed(2)} SOL` : "--";
                const funderInfo = w.funded_by ? ` ← ${String(w.funded_by).slice(0, 4)}..${String(w.funded_by).slice(-3)}` : "";
                return `
                <tr>
                  <td>#${esc(w.rank)}</td>
                  <td><span class="role-tag ${tagCls}">${esc(tagLbl)}</span></td>
                  <td><a href="${esc(w.solscan_url)}" target="_blank" rel="noopener"><code>${esc(dispAddr.slice(0, 5))}...${esc(dispAddr.slice(-4))}</code> ↗</a></td>
                  <td style="font-size:0.78rem">${esc(solInfo)}${esc(funderInfo)}</td>
                  <td><strong>${w.pct_of_supply != null ? esc(w.pct_of_supply) + "%" : "N/A"}</strong></td>
                </tr>`;
              }).join("")}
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
          <h4>🔓 ${esc(data.symbol)} Helius Insider &amp; Exit Dossier</h4>
          <span class="chip allow">✅ Unlocked</span>
        </div>
        <div class="muted" style="font-size:0.82rem">Non-LP Top-1: <strong>${dos.top1_whale_pct != null ? esc(dos.top1_whale_pct) + "%" : "N/A"}</strong> · Top-3: <strong>${dos.top3_whales_pct != null ? esc(dos.top3_whales_pct) + "%" : "N/A"}</strong> · Non-LP Top-10: <strong>${dos.top10_whales_pct != null ? esc(dos.top10_whales_pct) + "%" : "N/A"}</strong></div>
        <div class="muted" style="font-size:0.74rem;margin-top:4px">${esc(dos.holder_accounts_note || "")}</div>
        ${bundleBanner}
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
      try {
        stEl.textContent = "🔗 Connecting Solana wallet...";
        const conn = await ensureWalletConnected();
        if (!conn) {
          stEl.textContent = "Wallet connection cancelled.";
          return;
        }
        if (currency === "USDC" && typeof conn.wallet?.signOnlyBase64 === "function") {
          const gasRes = await executeGaslessX402Call(
            conn,
            "/api/pro/dossier",
            `/api/pro/dossier?token=${encodeURIComponent(data.mint)}&lang=${encodeURIComponent(currentLang)}`,
            (msg) => { stEl.textContent = msg; }
          );
          if (gasRes.ok && gasRes.data) {
            try { sessionStorage.setItem(`ag_dossier:${data.mint}`, JSON.stringify(gasRes.data)); } catch (_e) {}
            renderUnlockedDossier(gasRes.data);
            return;
          }
          if (gasRes.code !== "SELF_WALLET") {
            stEl.textContent = `⚠️ ${gasRes.error || "Gasless USDC payment failed (you can also use the SOL unlock button)."}`;
            return;
          }
        }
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
        stEl.textContent = `${conn.wallet.emoji || "🔗"} Approve micro-unlock in ${conn.wallet.name}...`;
        const txSig = await conn.wallet.signAndSendBase64(bData.transaction);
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
        stEl.textContent = `Wallet: ${err?.message || err}`;
      }
    }

    if ($("btn-unlock-sol")) $("btn-unlock-sol").onclick = () => runMicroUnlock("SOL");
    if ($("btn-unlock-usdc")) $("btn-unlock-usdc").onclick = () => runMicroUnlock("USDC");
    if (params.get("unlock") === "1" && $("dossier-unlock-box")) {
      const alreadyUnlocked = Boolean((() => {
        try { return sessionStorage.getItem(`ag_dossier:${data.mint}`); } catch (_e) { return ""; }
      })());
      if (!alreadyUnlocked) {
        $("dossier-unlock-box").classList.add("unlock-spotlight");
        setTimeout(() => $("dossier-unlock-box")?.scrollIntoView({ behavior: "smooth", block: "center" }), 250);
        if (!autoUnlockTriggered && (params.get("inapp") === "1" || hasAnyDetectedWallet())) {
          autoUnlockTriggered = true;
          setTimeout(() => runMicroUnlock("USDC"), 550);
        }
      }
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
        const conn = await ensureWalletConnected();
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

      const hasAnyExt = hasAnyDetectedWallet();
      const defaultInputVal = isBuy ? (swapCur === "SOL" ? "0.1" : "100") : (sellBalanceUi > 0 ? String(sellBalanceUi) : "1000");
      const actionBtnLbl = isBuy
        ? copyByLang({
            "zh-TW": `⚡ 一鍵安全買入 ${data.symbol}`,
            "zh-CN": `⚡ 一键安全买入 ${data.symbol}`,
            ko: `⚡ ${data.symbol} 원클릭 안전 매수`,
            en: `⚡ Instant Safe Buy ${data.symbol}`,
          })
        : copyByLang({
            "zh-TW": `🏃 一鍵賣出成 ${swapCur}`,
            "zh-CN": `🏃 一键卖出成 ${swapCur}`,
            ko: `🏃 ${swapCur}로 즉시 매도`,
            en: `🏃 Instant Sell to ${swapCur}`,
          });
      const balLbl = uiStrings?.lbl_balance || "Wallet Balance";
      const metamaskDeepHref = buildMetaMaskDeepLink(data.mint, `side=${swapSide}`);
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
        <div id="swap-fee-note" class="muted" style="font-size:0.74rem;margin-top:8px">${esc(copyByLang({
          "zh-TW": "經 Jupiter 路由結算（含 0.5% AlphaGate 平台費，簽名前於錢包清晰顯示）。NFA / DYOR。",
          "zh-CN": "经 Jupiter 路由结算（含 0.5% AlphaGate 平台费，签名前于钱包清晰显示）。NFA / DYOR。",
          ko: "Jupiter 라우팅 정산 (0.5% AlphaGate 플랫폼 수수료 포함). NFA / DYOR.",
          en: "Settled via Jupiter routing (0.5% AlphaGate platform fee shown in wallet before signing). NFA / DYOR.",
        }))}</div>
        <div class="swap-fallback-row">
          ${!hasAnyExt
            ? `<span>${esc(copyByLang({ "zh-TW": "📱 手機錢包直開：", "zh-CN": "📱 手机钱包直开：", ko: "📱 모바일 지갑 열기:", en: "📱 Open in mobile wallet:" }))}</span><span class="swap-pills"><a class="mini-pill" href="${esc(metamaskDeepHref)}">🦊 MetaMask App</a><a class="mini-pill" href="${esc(phantomDeepHref)}">👻 Phantom App</a><a class="mini-pill" href="${esc(solflareDeepHref)}">☀️ Solflare</a></span>`
            : `<span>${esc(copyByLang({ "zh-TW": "🔒 非託管簽名 · 支援 MetaMask / Phantom / Solflare", "zh-CN": "🔒 非托管签名 · 支持 MetaMask / Phantom / Solflare", ko: "🔒 비수탁 서명 · MetaMask / Phantom / Solflare 지원", en: "🔒 Non-custodial signing · MetaMask / Phantom / Solflare" }))}</span>`}
        </div>
        ${!isBlocked ? (() => {
          const pl = data.partner_links || {};
          const cfg = pl.configured || pl.referral_codes_configured || null;
          const items = [
            { key: "axiom", label: "💠 Axiom (-10% Fee)", href: pl.axiom_web_url || `https://axiom.trade/t/${encodeURIComponent(data.mint)}` },
            { key: "trojan", label: "🐴 Trojan (-10% Fee)", href: pl.trojan_tg_url || "https://t.me/solana_trojanbot" },
            { key: "gmgn", label: "⚡ GMGN.ai", href: pl.gmgn_web_url || `https://gmgn.ai/sol/token/${encodeURIComponent(data.mint)}` },
            { key: "bullx", label: "🐂 BullX (-10% Fee)", href: pl.bullx_web_url || `https://neo.bullx.io/terminal?chainId=1399811149&address=${encodeURIComponent(data.mint)}` },
          ].filter((it) => (cfg ? Boolean(cfg[it.key]) : it.key === "gmgn"));
          if (!items.length) return "";
          const pTitle = copyByLang({
            "zh-TW": "⚡ 免連錢包？用合作終端秒買（享手續費折扣）：",
            "zh-CN": "⚡ 免连钱包？用合作终端秒买（享手续费折扣）：",
            ko: "⚡ 지갑 연결 없이 제휴 터미널로 거래 (수수료 할인):",
            en: "⚡ Prefer zero wallet-connect? Trade via partner terminal (fee discount):",
          });
          return `
            <div class="partner-trade-box">
              <div class="partner-trade-title">${esc(pTitle)}</div>
              <div class="partner-btn-grid">
                ${items.map((it) => `<a class="partner-btn" href="${esc(it.href)}" target="_blank" rel="noopener">${esc(it.label)}</a>`).join("")}
              </div>
            </div>
          `;
        })() : ""}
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
          const feeNoteEl = $("swap-fee-note");
          if (feeNoteEl) {
            feeNoteEl.textContent = sw.fee_mode === "direct_native_sol"
              ? copyByLang({
                  "zh-TW": `Phantom 簽名畫面會顯示 0.5% 平台費轉去 AlphaGate (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)})。NFA / DYOR。`,
                  "zh-CN": `Phantom 签名画面会显示 0.5% 平台费转给 AlphaGate (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)})。NFA / DYOR。`,
                  en: `Wallet preview shows a 0.5% platform fee to AlphaGate (${String(data.fee_recipient || "").slice(0, 4)}…${String(data.fee_recipient || "").slice(-4)}). NFA / DYOR.`,
                })
              : copyByLang({
                  "zh-TW": "Jupiter 官方原生 feeAccount 路由結算（含 0.5% 平台費）。NFA / DYOR。",
                  "zh-CN": "Jupiter 官方原生 feeAccount 路由结算（含 0.5% 平台费）。NFA / DYOR。",
                  en: "Settled natively via Jupiter official feeAccount routing (0.5% platform fee). NFA / DYOR.",
                });
          }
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
        const inTok = isBuy ? swapCur : data.mint;
        const outTok = isBuy ? data.mint : swapCur;
        try {
          stBox.textContent = "🔗 Connecting Solana wallet...";
          const conn = await ensureWalletConnected();
          if (!conn) {
            stBox.textContent = "Wallet connection cancelled.";
            return;
          }
          stBox.textContent = `⚡ Building live Jupiter ${isBuy ? `${swapCur} → ${data.symbol}` : `${data.symbol} → ${swapCur}`} transaction...`;
          const payload = {
            input_token: inTok,
            output_token: outTok,
            input_amount: amt,
            slippage_bps: swapSlip,
            user_public_key: conn.pubkey,
            lang: currentLang,
          };
          if (!isBuy && sellExactRawOverride) payload.input_amount_raw = String(sellExactRawOverride);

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
          stBox.textContent = `${conn.wallet.emoji || "🔗"} Please approve in ${conn.wallet.name}...`;
          const txSig = await conn.wallet.signAndSendBase64(sw.swap_transaction_b64);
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
          stBox.textContent = `Wallet: ${err?.message || err}`;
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

  // Self-Serve $5 Verified Safe Token Spotlight Boost Modal
  const boostModal = $("boost-storefront-modal");
  let verifiedBoostMint = "";
  function openBoostModal(prefill = "") {
    if (!boostModal) return;
    boostModal.classList.remove("hidden");
    const inp = $("boost-token-input");
    if (inp && (prefill || activeTokenMint) && !inp.value.trim()) {
      inp.value = prefill || activeTokenMint;
    }
    if ($("boost-elig-box")) $("boost-elig-box").classList.add("hidden");
    if ($("boost-pay-actions")) $("boost-pay-actions").classList.add("hidden");
    if ($("boost-status-box")) $("boost-status-box").classList.add("hidden");
  }
  function closeBoostModal() {
    if (boostModal) boostModal.classList.add("hidden");
  }
  if ($("btn-open-boost-modal")) $("btn-open-boost-modal").onclick = () => openBoostModal(activeTokenMint || "");
  if ($("footer-open-boost-modal")) {
    $("footer-open-boost-modal").onclick = (ev) => {
      ev.preventDefault();
      openBoostModal(activeTokenMint || "");
    };
  }
  if ($("btn-close-boost-modal")) $("btn-close-boost-modal").onclick = closeBoostModal;
  if (boostModal) {
    boostModal.onclick = (ev) => {
      if (ev.target === boostModal) closeBoostModal();
    };
  }
  if ($("btn-boost-check")) {
    $("btn-boost-check").onclick = async () => {
      const tok = ($("boost-token-input")?.value || "").trim();
      const box = $("boost-elig-box");
      const acts = $("boost-pay-actions");
      if (!box) return;
      box.classList.remove("hidden");
      if (acts) acts.classList.add("hidden");
      if (!tok) {
        box.textContent = "Please paste a Solana Mint address or symbol.";
        return;
      }
      box.textContent = "⏳ Running on-chain safety verification...";
      const r = await fetch(`/api/boost/check?token=${encodeURIComponent(tok)}&lang=${encodeURIComponent(currentLang)}`);
      const j = await r.json();
      if (!r.ok) {
        box.textContent = `⚠️ ${j.error || "Token lookup failed."}`;
        return;
      }
      if (!j.eligible) {
        verifiedBoostMint = "";
        box.innerHTML = `🚨 <strong>Not Eligible:</strong> ${esc(j.reason || "Score below 70 or unverified.")}`;
        return;
      }
      verifiedBoostMint = j.mint;
      box.innerHTML = `✅ <strong>${esc(j.symbol)} Eligible (${esc(j.safety_score)}/100 · ${esc(j.swap_guard)})</strong><br/><span class="muted">24h Verified Spotlight Placement · $${Number(j.boost_price_usdc || 5).toFixed(2)} USDC (~${Number(j.boost_price_sol || 0.09).toFixed(4)} SOL)</span>`;
      if (acts) acts.classList.remove("hidden");
    };
  }
  async function runBoostCheckout(currency = "SOL") {
    const st = $("boost-status-box");
    if (!st || !verifiedBoostMint) return;
    st.classList.remove("hidden");
    try {
      st.textContent = "🔗 Connecting Solana wallet...";
      const conn = await ensureWalletConnected();
      if (!conn) {
        st.textContent = "Wallet connection cancelled.";
        return;
      }
      st.textContent = `⚡ Building Spotlight Boost (${currency}) transaction...`;
      const bRes = await fetch("/api/pay/build-tx", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan: "spotlight_boost", currency, payer: conn.pubkey, lang: currentLang }),
      });
      const bData = await bRes.json();
      if (!bRes.ok || !bData.transaction) {
        st.textContent = `⚠️ ${bData.error || "Could not build boost tx (try Pay SOL)."}`;
        return;
      }
      st.textContent = `${conn.wallet.emoji || "🔗"} Please approve in ${conn.wallet.name}...`;
      const txSig = await conn.wallet.signAndSendBase64(bData.transaction);
      if (!txSig) {
        st.textContent = "⚠️ Wallet did not return a signature.";
        return;
      }
      for (let attempt = 1; attempt <= 14; attempt++) {
        st.textContent = `⏳ Confirming boost on Solana (${attempt}/14)...`;
        await new Promise((r) => setTimeout(r, 1700));
        const pRes = await fetch("/api/boost/purchase", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Payment-Claim": bData.claim_token || "" },
          body: JSON.stringify({ token: verifiedBoostMint, tx_signature: txSig, claim_token: bData.claim_token || "", lang: currentLang }),
        });
        if (pRes.ok) {
          const pData = await pRes.json();
          st.innerHTML = `✅ <strong>${esc(pData.boost?.symbol || "Token")} is now LIVE in Spotlight for 24h!</strong>`;
          loadTrendingSpotlight();
          return;
        }
      }
      st.innerHTML = `⏳ Payment sent (<code>${esc(txSig)}</code>) — wait 5s and refresh.`;
    } catch (err) {
      st.textContent = `Wallet: ${err?.message || err}`;
    }
  }
  if ($("btn-boost-pay-sol")) $("btn-boost-pay-sol").onclick = () => runBoostCheckout("SOL");
  if ($("btn-boost-pay-usdc")) $("btn-boost-pay-usdc").onclick = () => runBoostCheckout("USDC");

  // PayAI x402 V2 Gasless Helper (signTransaction only -> PAYMENT-SIGNATURE -> PayAI /settle)
  async function executeGaslessX402Call(conn, endpoint, targetUrl, onStep) {
    onStep?.("⚡ Preparing PayAI gasless x402 V2 transaction...");
    const bRes = await fetch("/api/x402/build-gasless-tx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ payer: conn.pubkey, endpoint }),
    });
    const bData = await bRes.json();
    if (!bRes.ok || !bData.ok || !bData.transaction) {
      return { ok: false, code: bData.code || "", error: bData.error || "Unable to build gasless x402 transaction." };
    }
    onStep?.(`${conn.wallet.emoji || "🔗"} Sign gasless $${Number(bData.price_usdc || 0.01).toFixed(2)} USDC authorization in ${conn.wallet.name} (0 SOL gas)...`);
    const signedTxB64 = await conn.wallet.signOnlyBase64(bData.transaction);
    const paymentPayload = {
      x402Version: 2,
      accepted: bData.accepted,
      payload: { transaction: signedTxB64 },
    };
    const headerB64 = btoa(JSON.stringify(paymentPayload));
    onStep?.("⚡ Settling gaslessly on Solana via PayAI Facilitator...");
    const apiRes = await fetch(targetUrl, {
      headers: { "PAYMENT-SIGNATURE": headerB64 },
    });
    const apiJson = await apiRes.json().catch(() => ({}));
    let settleObj = null;
    const settleHdr = apiRes.headers.get("PAYMENT-RESPONSE") || apiRes.headers.get("X-PAYMENT-RESPONSE") || "";
    if (settleHdr) {
      try { settleObj = JSON.parse(atob(settleHdr)); } catch (_e) {}
    }
    const txSignature = String(apiJson?.billing?.signature || settleObj?.transaction || "");
    return {
      ok: apiRes.ok,
      status: apiRes.status,
      data: apiJson,
      signature: txSignature,
      error: String(apiJson?.error || ""),
    };
  }

  // Developer API Key & x402 Storefront Modal
  let x402TestCallCount = 0;
  const apiModal = $("api-storefront-modal");
  function openApiModal() {
    if (!apiModal) return;
    apiModal.classList.remove("hidden");
    try {
      const savedKey = localStorage.getItem("ag_live_api_key");
      if (savedKey && $("api-key-check-input") && !$("api-key-check-input").value) {
        $("api-key-check-input").value = savedKey;
      }
    } catch (_e) {}
  }
  function closeApiModal() {
    if (apiModal) apiModal.classList.add("hidden");
  }
  if ($("btn-open-api-modal")) $("btn-open-api-modal").onclick = openApiModal;
  if ($("footer-open-api-modal")) {
    $("footer-open-api-modal").onclick = (ev) => {
      ev.preventDefault();
      openApiModal();
    };
  }
  if ($("btn-close-api-modal")) $("btn-close-api-modal").onclick = closeApiModal;
  if (apiModal) {
    apiModal.onclick = (ev) => {
      if (ev.target === apiModal) closeApiModal();
    };
    apiModal.querySelectorAll("[data-buy-plan]").forEach((btn) => {
      btn.onclick = async () => {
        const plan = btn.dataset.buyPlan || "credit_pack";
        const currency = btn.dataset.buyCur || "SOL";
        const stEl = $("api-key-purchase-status");
        if (!stEl) return;
        stEl.classList.remove("hidden");
        try {
          stEl.textContent = "🔗 Connecting Solana wallet...";
          const conn = await ensureWalletConnected();
          if (!conn) {
            stEl.textContent = "Wallet connection cancelled.";
            return;
          }
          stEl.textContent = `⚡ Building ${plan} (${currency}) checkout transaction...`;
          const bRes = await fetch("/api/pay/build-tx", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ plan, currency, payer: conn.pubkey, lang: currentLang }),
          });
          const bData = await bRes.json();
          if (!bRes.ok || !bData.transaction) {
            stEl.textContent = `⚠️ ${bData.error || "Could not build checkout tx (try Pay SOL instead)."}`;
            return;
          }
          stEl.textContent = `${conn.wallet.emoji || "🔗"} Please approve in ${conn.wallet.name}...`;
          const txSig = await conn.wallet.signAndSendBase64(bData.transaction);
          if (!txSig) {
            stEl.textContent = "⚠️ Wallet did not return a signature.";
            return;
          }
          for (let attempt = 1; attempt <= 14; attempt++) {
            stEl.textContent = `⏳ Confirming payment & issuing API Key (${attempt}/14)...`;
            await new Promise((r) => setTimeout(r, 1700));
            const pRes = await fetch("/api/keys/purchase", {
              method: "POST",
              headers: { "Content-Type": "application/json", "X-Payment-Claim": bData.claim_token || "" },
              body: JSON.stringify({ plan, tx_signature: txSig, claim_token: bData.claim_token || "", lang: currentLang }),
            });
            if (pRes.ok) {
              const pData = await pRes.json();
              const issuedKey = pData.api_key || "";
              try { if (issuedKey) localStorage.setItem("ag_live_api_key", issuedKey); } catch (_e) {}
              if ($("api-key-check-input") && issuedKey) $("api-key-check-input").value = issuedKey;
              stEl.innerHTML = `✅ <strong>API Key Issued (${esc(pData.credits_remaining || pData.credits)} credits):</strong><br/><code>${esc(issuedKey)}</code><br/><span class="muted">Saved to browser storage — copy &amp; store safely!</span>`;
              return;
            }
          }
          stEl.innerHTML = `⏳ Payment sent (<code>${esc(txSig)}</code>) — wait 5s and contact support if key does not appear.`;
        } catch (err) {
          stEl.textContent = `Wallet: ${err?.message || err}`;
        }
      };
    });
  }

  if ($("btn-check-api-key")) {
    $("btn-check-api-key").onclick = async () => {
      const k = ($("api-key-check-input")?.value || "").trim();
      const out = $("api-key-check-result");
      if (!out) return;
      out.classList.remove("hidden");
      if (!k) {
        out.textContent = "Please paste an ag_live_... API key.";
        return;
      }
      const r = await fetch(`/api/keys/status?api_key=${encodeURIComponent(k)}`);
      const j = await r.json();
      if (!r.ok) {
        out.textContent = `⚠️ ${j.error || "Key not found"}`;
        return;
      }
      out.innerHTML = `✅ Plan: <strong>${esc(j.plan)}</strong> · Remaining Credits: <strong>${esc(j.credits_remaining)}</strong>${j.expires_at ? ` · Expires: ${esc(new Date(j.expires_at * 1000).toLocaleDateString())}` : " · Never expires"}`;
    };
  }

  if ($("btn-init-wsol-ata")) {
    $("btn-init-wsol-ata").onclick = async () => {
      const st = $("wsol-ata-status");
      if (!st) return;
      st.classList.remove("hidden");
      try {
        st.textContent = "🔗 Connecting Solana wallet (MetaMask / Phantom / Solflare)...";
        const conn = await ensureWalletConnected();
        if (!conn) {
          st.textContent = "Wallet connection cancelled.";
          return;
        }
        st.textContent = "⏳ Checking merchant WSOL feeAccount on Solana...";
        const r = await fetch("/api/pay/build-wsol-ata-tx", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ payer: conn.pubkey }),
        });
        const j = await r.json();
        if (!r.ok) {
          st.textContent = `⚠️ ${j.error || "Failed"}`;
          return;
        }
        if (j.already_initialized) {
          st.innerHTML = `✅ Merchant WSOL feeAccount is ALREADY active on-chain: <code>${esc(j.wsol_ata)}</code>! All SOL swaps use native Jupiter feeAccount.`;
          return;
        }
        st.textContent = `${conn.wallet.emoji || "🔗"} Approve 1-time WSOL ATA creation (~0.00204 SOL refundable rent) in ${conn.wallet.name}...`;
        const txSig = await conn.wallet.signAndSendBase64(j.transaction);
        st.innerHTML = `✅ <strong>Merchant WSOL ATA initialized!</strong> (<code>${esc(j.wsol_ata)}</code>) · <a href="https://solscan.io/tx/${encodeURIComponent(txSig || "")}" target="_blank" rel="noopener">Solscan ↗</a>`;
      } catch (err) {
        st.textContent = `Wallet: ${err?.message || err}`;
      }
    };
  }

  if ($("btn-test-x402-gasless")) {
    $("btn-test-x402-gasless").onclick = async () => {
      const stEl = $("api-key-purchase-status");
      if (!stEl) return;
      stEl.classList.remove("hidden");
      try {
        stEl.textContent = "🔗 Connecting Solana wallet...";
        const conn = await ensureWalletConnected();
        if (!conn) {
          stEl.textContent = "Wallet connection cancelled.";
          return;
        }
        if (typeof conn.wallet?.signOnlyBase64 !== "function") {
          stEl.textContent = "⚠️ Connected wallet does not support signTransaction for gasless x402 V2.";
          return;
        }
        const res = await executeGaslessX402Call(
          conn,
          "/api/pro/clmm-range",
          `/api/pro/clmm-range?token=SOL&capital_usd=2000&lang=${encodeURIComponent(currentLang)}`,
          (msg) => { stEl.textContent = msg; }
        );
        if (!res.ok) {
          stEl.textContent = `⚠️ ${res.error || `HTTP ${res.status} settlement failed.`}`;
          return;
        }
        x402TestCallCount += 1;
        const opt = res.data?.optimal_range || {};
        const rangeTxt = opt.range_label ? `SOL Optimal LP Range: <strong>${esc(opt.range_label)}</strong> (7d survival ${esc(opt.survival_7d_pct)}%)` : "CLMM response unlocked";
        const txLink = res.signature
          ? ` · <a href="https://solscan.io/tx/${encodeURIComponent(res.signature)}" target="_blank" rel="noopener">Solscan Tx ↗</a>`
          : "";
        stEl.innerHTML = `✅ <strong>PayAI x402 V2 Gasless Settlement #${x402TestCallCount} Confirmed ($0.01 USDC · 0 SOL Gas)!</strong>${txLink}<br/><span class="muted">${rangeTxt} · Click again to run another verified call.</span>`;
      } catch (err) {
        stEl.textContent = `Wallet: ${err?.message || err}`;
      }
    };
  }

  if (params.get("api") === "1" || params.get("setup_wsol") === "1") {
    openApiModal();
    if (params.get("setup_wsol") === "1" && $("wsol-setup-details")) {
      $("wsol-setup-details").classList.remove("hidden");
      $("wsol-setup-details").open = true;
    }
  }

  if ($("btn-close-wallet-modal")) $("btn-close-wallet-modal").onclick = () => closeWalletPickerModal(null);
  if ($("wallet-picker-modal")) {
    $("wallet-picker-modal").onclick = (ev) => {
      if (ev.target === $("wallet-picker-modal")) closeWalletPickerModal(null);
    };
  }
  if ($("btn-disconnect-wallet")) {
    $("btn-disconnect-wallet").onclick = async () => {
      try { await activeWallet?.disconnect?.(); } catch (_e) {}
      activeWallet = null;
      walletPubkey = "";
      updateConnectedWalletBtn();
      renderWalletPickerOptions();
    };
  }

  // Event listeners
  $("lang-select").onchange = (ev) => {
    loadI18n(ev.target.value).then(() => {
      runQuickAudit(activeTokenMint || $("token-input").value, true);
      loadTrendingSpotlight();
    });
  };
  $("btn-connect-wallet").onclick = () => openWalletPickerModal();
  if (params.get("inapp") === "1") {
    setTimeout(async () => {
      await ensureMetaMaskSolanaBridge();
      const first = getAvailableSolanaWallets().find((w) => w.detected && w.kind !== "metamask_fallback");
      if (first) {
        try {
          const pk = await first.connect();
          if (pk) {
            activeWallet = first;
            walletPubkey = pk;
            updateConnectedWalletBtn();
          }
        } catch (_e) {}
      }
    }, 300);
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
