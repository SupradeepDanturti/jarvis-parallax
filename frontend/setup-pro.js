// Zero-Friction QR Onboarding & Offline Ed25519 Pro License Management.
// Strict CSP: no inline styles, no inline event handlers, zero secrets in localStorage.
let setupStatusData = null;
let licenseStatusData = null;
let setupChatGptData = null;
let setupProLoading = false;
let setupProBusy = false;
let setupProMessage = '';
let setupProError = false;
let setupProEpoch = 0;
let setupProTimer = null;

function resetSetupPro() {
  setupProEpoch++;
  clearTimeout(setupProTimer);
  setupProTimer = null;
  setupStatusData = null;
  licenseStatusData = null;
  setupChatGptData = null;
  setupProLoading = false;
  setupProBusy = false;
  setupProMessage = '';
  setupProError = false;
}

function isSafeQrDataUri(value) {
  return typeof value === 'string' && value.startsWith('data:image/svg+xml;base64,');
}

function isSafeHttpsUrl(value) {
  return typeof value === 'string' && /^https:\/\/[^\s"'<>]+$/i.test(value);
}

function setupProScreen() {
  return `<section class="setup-pro-shell" id="setup-pro-root" aria-live="polite">${renderSetupProBody()}</section>`;
}

function renderChecklistCard(setup) {
  const steps = Array.isArray(setup.steps) ? setup.steps : [];
  const done = Number(setup.completedSteps || 0);
  const total = Math.max(1, Number(setup.totalSteps || steps.length || 5));
  const pct = Math.round((done / total) * 100);
  return `<article class="setup-glass-card">
    <div class="setup-card-head">
      <div>
        <span class="setup-kicker">60-SECOND ONBOARDING</span>
        <h2>Tablet &amp; Cockpit Checklist</h2>
      </div>
      <span class="setup-badge ${done === total ? 'is-done' : ''}">${done} / ${total} Complete</span>
    </div>
    <div class="setup-progress-wrap">
      <div class="setup-progress-meta">
        <span>Setup progress</span>
        <strong>${pct}%</strong>
      </div>
      <progress class="setup-progress" value="${done}" max="${total}">${pct}%</progress>
    </div>
    <ul class="setup-steps">
      ${steps.map((step, index) => `<li class="setup-step ${step.done ? 'is-done' : ''}">
        <span class="setup-step-dot" aria-hidden="true">${step.done ? '✓' : index + 1}</span>
        <div class="setup-step-body">
          <strong>${escapeHtml(step.title)}</strong>
          <p>${escapeHtml(step.detail)}</p>
        </div>
      </li>`).join('')}
    </ul>
  </article>`;
}

function renderQrCards(setup) {
  const step1Img = isSafeQrDataUri(setup.setupQrDataUri)
    ? `<div class="setup-qr-frame"><img class="setup-qr-img" src="${escapeHtml(setup.setupQrDataUri)}" alt="QR code for local CA certificate setup"></div>`
    : `<div class="setup-qr-placeholder">Connect this PC to Wi-Fi to generate the setup QR code.</div>`;

  const step2Img = isSafeQrDataUri(setup.dashboardQrDataUri)
    ? `<div class="setup-qr-frame"><img class="setup-qr-img" src="${escapeHtml(setup.dashboardQrDataUri)}" alt="QR code for encrypted HTTPS dashboard"></div>`
    : `<div class="setup-qr-placeholder">Waiting for a local Wi-Fi address.</div>`;

  const pending = Array.isArray(setup.pendingList) ? setup.pendingList : [];
  const pendingHtml = pending.length
    ? `<div class="setup-pending-box">
        <span class="setup-kicker">PENDING APPROVAL (${pending.length})</span>
        ${pending.map(device => `<div class="setup-pending-item">
          <div class="setup-pending-meta">
            <strong>${escapeHtml(device.name)}</strong>
            Fingerprint ${escapeHtml(device.fingerprint)} · ${escapeHtml(device.address)}
          </div>
          <div class="setup-actions-row">
            <button type="button" class="setup-btn setup-btn-primary" data-setup-approve="${escapeHtml(device.id)}" ${setupProBusy ? 'disabled' : ''}>Approve</button>
            <button type="button" class="setup-btn setup-btn-danger" data-setup-reject="${escapeHtml(device.id)}" ${setupProBusy ? 'disabled' : ''}>Reject</button>
          </div>
        </div>`).join('')}
      </div>`
    : '';

  return `<div class="setup-qr-grid">
    <article class="setup-glass-card">
      <div class="setup-card-head">
        <div>
          <span class="setup-kicker">STEP 1 · PUBLIC CA CERT</span>
          <h2>Scan to Trust Local HTTPS</h2>
        </div>
        <span class="setup-badge ${setup.httpsReady ? 'is-done' : 'is-pending'}">${setup.httpsReady ? 'CA Ready' : 'CA Needed'}</span>
      </div>
      <div class="setup-qr-body">
        ${step1Img}
        <div class="setup-qr-details">
          <p class="section-note">Point your tablet camera at this QR code to download and install <strong>G16 Dashboard CA.cer</strong> once. No tokens or controls are served on port ${escapeHtml(setup.setupPort)}.</p>
          ${setup.setupUrl ? `<code class="setup-url-pill">${escapeHtml(setup.setupUrl)}</code>` : ''}
          ${setup.caFingerprint ? `<div class="setup-fp-box">
            <span class="setup-fp-label">Verify CA SHA-256 Fingerprint</span>
            <code class="setup-fp-code">${escapeHtml(setup.caFingerprintFormatted || setup.caFingerprint)}</code>
            <div class="setup-actions-row">
              <button type="button" class="setup-btn" id="setup-copy-fp">Copy SHA-256</button>
            </div>
          </div>` : `<p class="section-note">Local CA certificate not generated yet on this machine.</p>`}
        </div>
      </div>
    </article>

    <article class="setup-glass-card">
      <div class="setup-card-head">
        <div>
          <span class="setup-kicker">STEP 2 · ENCRYPTED DASHBOARD</span>
          <h2>Scan to Open AetherDeck</h2>
        </div>
        <span class="setup-badge ${setup.approvedTablets > 0 ? 'is-done' : ''}">${Number(setup.approvedTablets || 0)} Tablet${setup.approvedTablets === 1 ? '' : 's'} Paired</span>
      </div>
      <div class="setup-qr-body">
        ${step2Img}
        <div class="setup-qr-details">
          <p class="section-note">After installing the CA certificate, scan this code on your tablet to open encrypted HTTPS and request approval. Match the 8-character device fingerprint before approving.</p>
          ${setup.dashboardUrl ? `<code class="setup-url-pill">${escapeHtml(setup.dashboardUrl)}</code>` : ''}
          <div class="setup-actions-row">
            <button type="button" class="setup-btn" data-go="devices">Manage all devices</button>
            <button type="button" class="setup-btn" id="setup-refresh-btn" ${setupProLoading ? 'disabled' : ''}>Refresh status</button>
          </div>
        </div>
      </div>
      ${pendingHtml}
    </article>
  </div>`;
}

function renderLicenseCard(license, isOwner) {
  const freeItems = license?.features?.free || [];
  const proItems = license?.features?.pro || [];
  const isPro = Boolean(license?.isPro);
  const tierLabel = isPro ? String(license.activeTier || 'pro').toUpperCase() : 'FREE';
  const checkoutUrl = isSafeHttpsUrl(license?.checkoutUrl) ? license.checkoutUrl : 'https://aetherdeck.app/pro';

  const activeDetails = isPro
    ? `<div class="license-active-grid">
        <div class="license-active-item"><span>Plan</span><strong>AetherDeck ${escapeHtml(tierLabel)}</strong></div>
        <div class="license-active-item"><span>License ID</span><strong>${escapeHtml(license.licenseId || 'Verified')}</strong></div>
        <div class="license-active-item"><span>Licensed To</span><strong>${escapeHtml(license.email || 'Private')}</strong></div>
        <div class="license-active-item"><span>Issued</span><strong>${escapeHtml(license.issuedAt ? new Date(license.issuedAt).toLocaleDateString() : '—')}</strong></div>
      </div>`
    : '';

  const ownerControls = isOwner
    ? (isPro
        ? `<div class="license-form">
            <div class="setup-actions-row">
              <button type="button" class="setup-btn setup-btn-danger" id="license-deactivate-btn" ${setupProBusy ? 'disabled' : ''}>Remove license</button>
            </div>
            <p class="setup-status-msg ${setupProError ? 'is-error' : ''}" id="setup-license-status" role="status">${escapeHtml(setupProMessage)}</p>
          </div>`
        : `<form class="license-form" id="license-activate-form">
            <label for="license-key-input">Offline Ed25519 License Key (ADPRO1... / JPPRO1...)</label>
            <input class="license-input" id="license-key-input" name="key" type="text" autocomplete="off" spellcheck="false" placeholder="ADPRO1.eyJlbWFpbCI6..." required ${setupProBusy ? 'disabled' : ''}>
            <div class="setup-actions-row">
              <button type="submit" class="setup-btn setup-btn-primary" ${setupProBusy ? 'disabled' : ''}>Activate Pro License</button>
              <a class="setup-btn" href="${escapeHtml(checkoutUrl)}" target="_blank" rel="noopener noreferrer">Get Pro · ${escapeHtml(license?.price || '$29 one-time')}</a>
            </div>
            <p class="setup-status-msg ${setupProError ? 'is-error' : ''}" id="setup-license-status" role="status">${escapeHtml(setupProMessage)}</p>
          </form>`)
    : `<p class="section-note">Activate or remove a Pro license key from the approved PC browser at <code>https://localhost:18761/#setup</code>. Verification is 100% offline using Ed25519 cryptography.</p>`;

  return `<article class="setup-glass-card ${isPro ? 'pro-highlight' : ''}">
    <div class="setup-card-head">
      <div>
        <span class="setup-kicker">OFFLINE ED25519 LICENSE · NO SUBSCRIPTION</span>
        <h2>AetherDeck Free vs Pro</h2>
      </div>
      <span class="setup-badge ${isPro ? 'is-pro' : ''}">${escapeHtml(tierLabel)} TIER</span>
    </div>
    ${activeDetails}
    <div class="pro-compare-grid">
      <div class="pro-tier-col">
        <div class="pro-tier-head">
          <h3>Free</h3>
          <span class="pro-price">$0</span>
        </div>
        <ul class="pro-feature-list">
          ${freeItems.map(item => `<li><strong>${escapeHtml(item.title)}</strong>${escapeHtml(item.detail)}</li>`).join('')}
        </ul>
      </div>
      <div class="pro-tier-col tier-pro">
        <div class="pro-tier-head">
          <h3>AetherDeck Pro</h3>
          <span class="pro-price">${escapeHtml(license?.price || '$29 one-time')}</span>
        </div>
        <ul class="pro-feature-list">
          ${proItems.map(item => `<li><strong>${escapeHtml(item.title)}</strong>${escapeHtml(item.detail)}</li>`).join('')}
        </ul>
      </div>
    </div>
    ${ownerControls}
  </article>`;
}

function renderChatGptShortcutCard(cgStatus) {
  let badgeClass = '';
  let badgeText = 'Setup Needed';
  let summary = 'Connect your ChatGPT subscription in one step to power Jarvis and your local AI workspace.';
  if (cgStatus) {
    if (!cgStatus.harnessLinked) {
      badgeClass = 'is-pending';
      badgeText = 'Link Needed';
      summary = 'The local AI engine is not linked yet. Open this screen for setup status and options.';
    } else if (!cgStatus.harnessReachable) {
      badgeClass = 'is-pending';
      badgeText = 'Starting…';
      summary = 'Local Personal Agent Harness is offline or still starting up.';
    } else if (cgStatus.chatgpt?.pending === true) {
      badgeClass = 'is-pending';
      badgeText = 'Waiting for Sign-In';
      summary = 'Finish entering your device code on OpenAI to complete sign-in.';
    } else if (cgStatus.chatgpt?.connected === true) {
      const count = Number(cgStatus.chatgpt.count) || 0;
      badgeClass = 'is-done';
      badgeText = count > 0 ? `Connected · ${count} models` : 'Connected';
      summary = 'Your ChatGPT account is connected and ready for Jarvis.';
    }
  }
  return `<article class="setup-glass-card setup-chatgpt-shortcut">
    <div class="setup-chatgpt-copy">
      <span class="setup-kicker">AI ENGINE · OPENAI ACCOUNT</span>
      <h2>Connect ChatGPT (AI Engine)</h2>
      <p>${escapeHtml(summary)}</p>
    </div>
    <div class="setup-chatgpt-right">
      <span class="setup-badge ${badgeClass}">${escapeHtml(badgeText)}</span>
      <button type="button" class="setup-btn setup-btn-primary" data-go="chatgpt">${cgStatus?.chatgpt?.connected ? 'Manage ChatGPT' : 'Sign in with ChatGPT'}</button>
    </div>
  </article>`;
}

function renderSetupProBody() {
  const isOwner = Boolean(state.auth?.owner);
  if (!state.paired) {
    return `<div class="setup-owner-notice">Approve this browser first to view setup and license status.</div>`;
  }
  if (!isOwner) {
    return `<div class="setup-owner-notice">
      <strong>PC Owner Screen Required for Pairing &amp; Licensing.</strong><br>
      Open <code>https://localhost:18761/#setup</code> on your Windows PC to view tablet pairing QR codes, approve pending tablets, or activate your AetherDeck Pro key.
    </div>
    ${licenseStatusData ? renderLicenseCard(licenseStatusData, false) : `<article class="setup-glass-card"><p class="section-note">Loading license details…</p></article>`}`;
  }
  if (!setupStatusData && !licenseStatusData && setupProLoading) {
    return `<article class="setup-glass-card"><p class="section-note">Loading setup status and QR codes…</p></article>`;
  }
  return `${renderChatGptShortcutCard(setupChatGptData)}
    ${setupStatusData ? renderChecklistCard(setupStatusData) : ''}
    ${setupStatusData ? renderQrCards(setupStatusData) : ''}
    ${licenseStatusData ? renderLicenseCard(licenseStatusData, true) : ''}`;
}

function paintSetupPro() {
  const root = document.querySelector('#setup-pro-root');
  if (!root || state.page !== 'setup') return;
  const activeKeyInput = document.querySelector('#license-key-input');
  const draftKey = activeKeyInput ? activeKeyInput.value : '';
  const hadFocus = document.activeElement === activeKeyInput;
  root.innerHTML = renderSetupProBody();
  const nextKeyInput = document.querySelector('#license-key-input');
  if (nextKeyInput && draftKey) {
    nextKeyInput.value = draftKey;
    if (hadFocus) nextKeyInput.focus();
  }
}

async function refreshSetupPro(silent = false) {
  if (!state.paired || state.page !== 'setup') return;
  const epoch = setupProEpoch;
  if (!silent) {
    setupProLoading = true;
    paintSetupPro();
  }
  try {
    const isOwner = Boolean(state.auth?.owner);
    const [lic, setup, chatgpt] = await Promise.all([
      api('/api/license'),
      isOwner ? api('/api/setup/status') : Promise.resolve(null),
      isOwner ? api('/api/setup/chatgpt').catch(() => null) : Promise.resolve(null),
    ]);
    if (!state.paired || epoch !== setupProEpoch || state.page !== 'setup') return;
    licenseStatusData = lic;
    setupStatusData = setup;
    setupChatGptData = chatgpt;
  } catch (error) {
    if (epoch === setupProEpoch && !silent) {
      setupProError = true;
      setupProMessage = error.message;
    }
  } finally {
    if (epoch === setupProEpoch) {
      setupProLoading = false;
      paintSetupPro();
      clearTimeout(setupProTimer);
      if (state.paired && state.page === 'setup' && state.auth?.owner && document.visibilityState === 'visible') {
        setupProTimer = setTimeout(() => refreshSetupPro(true), 5000);
      }
    }
  }
}

function mountSetupPro() {
  clearTimeout(setupProTimer);
  setupProTimer = null;
  if (state.page !== 'setup' || !state.paired) return;
  refreshSetupPro(false);
}

document.addEventListener('submit', async (event) => {
  if (event.target.id !== 'license-activate-form') return;
  event.preventDefault();
  if (!state.auth?.owner || setupProBusy) return;
  const input = document.querySelector('#license-key-input');
  const key = (input?.value || '').trim();
  if (!key) return;
  const epoch = setupProEpoch;
  setupProBusy = true;
  setupProError = false;
  setupProMessage = 'Verifying Ed25519 signature offline…';
  paintSetupPro();
  try {
    const updated = await api('/api/license/activate', {
      method: 'POST',
      body: JSON.stringify({ key }),
    });
    if (epoch !== setupProEpoch) return;
    licenseStatusData = updated;
    setupProError = false;
    setupProMessage = 'AetherDeck Pro activated. Welcome aboard, sir.';
    toast('AetherDeck Pro activated.');
    await refreshSetupPro(true);
  } catch (error) {
    if (epoch === setupProEpoch) {
      setupProError = true;
      setupProMessage = error.message;
      toast(error.message);
    }
  } finally {
    if (epoch === setupProEpoch) {
      setupProBusy = false;
      paintSetupPro();
    }
  }
});

document.addEventListener('click', async (event) => {
  const root = event.target.closest('#setup-pro-root');
  if (!root) return;

  const copyBtn = event.target.closest('#setup-copy-fp');
  if (copyBtn && setupStatusData?.caFingerprint) {
    try {
      await navigator.clipboard.writeText(setupStatusData.caFingerprintFormatted || setupStatusData.caFingerprint);
      toast('CA SHA-256 fingerprint copied.');
    } catch {
      toast('Select and copy the fingerprint manually.');
    }
    return;
  }

  const refreshBtn = event.target.closest('#setup-refresh-btn');
  if (refreshBtn && !setupProLoading) {
    await refreshSetupPro(false);
    return;
  }

  const approveBtn = event.target.closest('[data-setup-approve],[data-setup-reject]');
  if (approveBtn && state.auth?.owner && !setupProBusy) {
    const id = approveBtn.dataset.setupApprove || approveBtn.dataset.setupReject;
    const action = approveBtn.dataset.setupApprove ? 'approve' : 'revoke';
    const epoch = setupProEpoch;
    setupProBusy = true;
    paintSetupPro();
    try {
      await api(`/api/devices/${encodeURIComponent(id)}/${action}`, { method: 'POST' });
      if (epoch !== setupProEpoch) return;
      toast(action === 'approve' ? 'Tablet approved.' : 'Request rejected.');
      await refreshSetupPro(true);
    } catch (error) {
      if (epoch === setupProEpoch) toast(error.message);
    } finally {
      if (epoch === setupProEpoch) {
        setupProBusy = false;
        paintSetupPro();
      }
    }
    return;
  }

  const deactivateBtn = event.target.closest('#license-deactivate-btn');
  if (deactivateBtn && state.auth?.owner && !setupProBusy) {
    if (deactivateBtn.dataset.confirm !== 'yes') {
      deactivateBtn.dataset.confirm = 'yes';
      deactivateBtn.textContent = 'Confirm remove license';
      return;
    }
    const epoch = setupProEpoch;
    setupProBusy = true;
    setupProError = false;
    setupProMessage = '';
    paintSetupPro();
    try {
      licenseStatusData = await api('/api/license/deactivate', { method: 'POST' });
      if (epoch !== setupProEpoch) return;
      setupProMessage = 'Pro license removed from this PC.';
      toast('Pro license removed.');
      await refreshSetupPro(true);
    } catch (error) {
      if (epoch === setupProEpoch) {
        setupProError = true;
        setupProMessage = error.message;
        toast(error.message);
      }
    } finally {
      if (epoch === setupProEpoch) {
        setupProBusy = false;
        paintSetupPro();
      }
    }
  }
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') {
    clearTimeout(setupProTimer);
    setupProTimer = null;
  } else if (state.page === 'setup' && state.paired) {
    refreshSetupPro(true);
  }
});
