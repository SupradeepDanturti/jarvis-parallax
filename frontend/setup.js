// Zero-Friction QR Tablet Onboarding.
// Strict CSP: no inline styles, no inline event handlers, zero secrets in localStorage.
let setupStatusData = null;
let setupChatGptData = null;
let setupLoading = false;
let setupBusy = false;
let setupMessage = '';
let setupError = false;
let setupEpoch = 0;
let setupTimer = null;

function resetSetup() {
  setupEpoch++;
  clearTimeout(setupTimer);
  setupTimer = null;
  setupStatusData = null;
  setupChatGptData = null;
  setupLoading = false;
  setupBusy = false;
  setupMessage = '';
  setupError = false;
}

function isSafeQrDataUri(value) {
  return typeof value === 'string' && value.startsWith('data:image/svg+xml;base64,');
}

function setupScreen() {
  return `<section class="setup-shell" id="setup-root" aria-live="polite">${renderSetupBody()}</section>`;
}

function renderChecklistCard(setup) {
  const steps = Array.isArray(setup.steps) ? setup.steps : [];
  const done = Number(setup.completedSteps || 0);
  const total = Math.max(1, Number(setup.totalSteps || steps.length || 4));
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
            <button type="button" class="setup-btn setup-btn-primary" data-setup-approve="${escapeHtml(device.id)}" ${setupBusy ? 'disabled' : ''}>Approve</button>
            <button type="button" class="setup-btn setup-btn-danger" data-setup-reject="${escapeHtml(device.id)}" ${setupBusy ? 'disabled' : ''}>Reject</button>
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
            <button type="button" class="setup-btn" id="setup-refresh-btn" ${setupLoading ? 'disabled' : ''}>Refresh status</button>
          </div>
        </div>
      </div>
      ${pendingHtml}
    </article>
  </div>`;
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
      summary = 'Finish signing in with OpenAI to complete setup.';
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

function renderSetupBody() {
  const isOwner = Boolean(state.auth?.owner);
  if (!state.paired) {
    return `<div class="setup-owner-notice">Approve this browser first to view setup status.</div>`;
  }
  if (!isOwner) {
    return `<div class="setup-owner-notice">
      <strong>PC Owner Screen Required for Pairing.</strong><br>
      Open <code>https://localhost:18761/#setup</code> on your Windows PC to view tablet pairing QR codes and approve pending tablets.
    </div>`;
  }
  if (!setupStatusData && setupLoading) {
    return `<article class="setup-glass-card"><p class="section-note">Loading setup status and QR codes…</p></article>`;
  }
  const statusLine = setupMessage
    ? `<p class="setup-status-msg ${setupError ? 'is-error' : ''}" id="setup-status-msg" role="status">${escapeHtml(setupMessage)}</p>`
    : '';
  return `${statusLine}
    ${renderChatGptShortcutCard(setupChatGptData)}
    ${setupStatusData ? renderChecklistCard(setupStatusData) : ''}
    ${setupStatusData ? renderQrCards(setupStatusData) : ''}`;
}

function paintSetup() {
  const root = document.querySelector('#setup-root');
  if (!root || state.page !== 'setup') return;
  root.innerHTML = renderSetupBody();
}

async function refreshSetup(silent = false) {
  if (!state.paired || state.page !== 'setup') return;
  const epoch = setupEpoch;
  if (!silent) {
    setupLoading = true;
    paintSetup();
  }
  try {
    const isOwner = Boolean(state.auth?.owner);
    if (!isOwner) return;
    const [setup, chatgpt] = await Promise.all([
      api('/api/setup/status'),
      api('/api/setup/chatgpt').catch(() => null),
    ]);
    if (!state.paired || epoch !== setupEpoch || state.page !== 'setup') return;
    setupStatusData = setup;
    setupChatGptData = chatgpt;
    setupError = false;
    setupMessage = '';
  } catch (error) {
    if (epoch === setupEpoch && !silent) {
      setupError = true;
      setupMessage = error.message;
    }
  } finally {
    if (epoch === setupEpoch) {
      setupLoading = false;
      paintSetup();
      clearTimeout(setupTimer);
      if (state.paired && state.page === 'setup' && state.auth?.owner && document.visibilityState === 'visible') {
        setupTimer = setTimeout(() => refreshSetup(true), 5000);
      }
    }
  }
}

function mountSetup() {
  clearTimeout(setupTimer);
  setupTimer = null;
  if (state.page !== 'setup' || !state.paired) return;
  refreshSetup(false);
}

document.addEventListener('click', async (event) => {
  const root = event.target.closest('#setup-root');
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
  if (refreshBtn && !setupLoading) {
    await refreshSetup(false);
    return;
  }

  const approveBtn = event.target.closest('[data-setup-approve],[data-setup-reject]');
  if (approveBtn && state.auth?.owner && !setupBusy) {
    const id = approveBtn.dataset.setupApprove || approveBtn.dataset.setupReject;
    const action = approveBtn.dataset.setupApprove ? 'approve' : 'revoke';
    const epoch = setupEpoch;
    setupBusy = true;
    paintSetup();
    try {
      await api(`/api/devices/${encodeURIComponent(id)}/${action}`, { method: 'POST' });
      if (epoch !== setupEpoch) return;
      toast(action === 'approve' ? 'Tablet approved.' : 'Request rejected.');
      await refreshSetup(true);
    } catch (error) {
      if (epoch === setupEpoch) toast(error.message);
    } finally {
      if (epoch === setupEpoch) {
        setupBusy = false;
        paintSetup();
      }
    }
  }
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') {
    clearTimeout(setupTimer);
    setupTimer = null;
  } else if (state.page === 'setup' && state.paired) {
    refreshSetup(true);
  }
});
