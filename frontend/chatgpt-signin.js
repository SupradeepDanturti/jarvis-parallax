// Dedicated "Sign in with ChatGPT" & OpenCode API Key Screen.
// Strict CSP: zero inline styles, zero inline event handlers, zero external CDNs, zero secrets in localStorage.
const CHATGPT_DEVICE_URL = 'https://auth.openai.com/codex/device';

function isVerifiedOpenAiUrl(raw) {
  if (!raw || typeof raw !== 'string') return false;
  if (raw === CHATGPT_DEVICE_URL) return true;
  try {
    const u = new URL(raw);
    return u.origin === 'https://auth.openai.com' && u.pathname === '/oauth/authorize' && !u.hash;
  } catch {
    return false;
  }
}

let chatgptData = null;
let chatgptLoading = false;
let chatgptBusy = false;
let chatgptMessage = '';
let chatgptError = false;
let chatgptCopied = false;
let chatgptEpoch = 0;
let chatgptTimer = null;

function resetChatGptSignIn() {
  chatgptEpoch++;
  clearTimeout(chatgptTimer);
  chatgptTimer = null;
  chatgptData = null;
  chatgptLoading = false;
  chatgptBusy = false;
  chatgptMessage = '';
  chatgptError = false;
  chatgptCopied = false;
}

function chatgptBadgeInfo(status) {
  if (!status) return { cls: '', label: 'Checking…' };
  if (!status.harnessLinked) return { cls: 'is-offline', label: 'Workspace Not Linked' };
  if (!status.harnessReachable) return { cls: 'is-offline', label: 'Local Engine Offline' };
  const cg = status.chatgpt || {};
  if (cg.pending === true) return { cls: 'is-pending', label: 'Waiting for Sign-In' };
  if (cg.connected === true) {
    const count = Number(cg.count) || 0;
    return { cls: 'is-connected', label: count > 0 ? `Connected · ${count} models` : 'Connected' };
  }
  if (!status.available) return { cls: 'is-offline', label: 'Unavailable' };
  return { cls: '', label: 'Not Connected' };
}

function renderChatGptHero(status) {
  const cg = status?.chatgpt || {};
  const badge = chatgptBadgeInfo(status);
  const linked = Boolean(status?.harnessLinked);
  const reachable = Boolean(status?.harnessReachable);
  const available = Boolean(status?.available);
  const pending = cg.pending === true;
  const connected = cg.connected === true;
  const verifiedUrl = isVerifiedOpenAiUrl(cg.url) ? cg.url : null;

  let bodyHtml = '';
  if (!status && chatgptLoading) {
    bodyHtml = `<p class="chatgpt-note" role="status">Checking your local AI engine connection…</p>`;
  } else if (!linked) {
    bodyHtml = `<div class="chatgpt-device-panel">
      <p class="chatgpt-device-label">The local Personal Agent Harness is not linked to AetherDeck on this PC yet.</p>
      <p class="chatgpt-note">Launch AetherDeck with the bundled AI engine (or link your local Harness workspace), then refresh this screen to sign in with your ChatGPT account.</p>
      <div class="chatgpt-actions">
        <button type="button" class="chatgpt-btn chatgpt-btn-primary" id="chatgpt-refresh-status-btn" ${chatgptBusy ? 'disabled' : ''}>Refresh status</button>
      </div>
    </div>`;
  } else if (!reachable) {
    bodyHtml = `<div class="chatgpt-device-panel">
      <p class="chatgpt-device-label">${escapeHtml(status.error || 'The local Personal Agent Harness is starting or unreachable.')}</p>
      <p class="chatgpt-note">Keep AetherDeck running from the system tray and wait a few seconds before checking again.</p>
      <div class="chatgpt-actions">
        <button type="button" class="chatgpt-btn chatgpt-btn-primary" id="chatgpt-refresh-status-btn" ${chatgptBusy ? 'disabled' : ''}>Retry connection</button>
      </div>
    </div>`;
  } else if (pending) {
    const isBrowserMode = cg.mode === 'browser' || (!cg.code && verifiedUrl && verifiedUrl !== CHATGPT_DEVICE_URL);
    if (isBrowserMode) {
      const continueLink = verifiedUrl
        ? `<a class="chatgpt-btn chatgpt-btn-primary" href="${escapeHtml(verifiedUrl)}" target="_blank" rel="noopener noreferrer">Continue in ChatGPT ↗</a>`
        : '';
      bodyHtml = `<div class="chatgpt-device-panel" aria-live="polite">
        <p class="chatgpt-device-label">Finish signing in with ChatGPT in your browser — no code needed.</p>
        <div class="chatgpt-actions">
          ${continueLink}
          <button type="button" class="chatgpt-btn" id="chatgpt-device-fallback-btn" ${chatgptBusy ? 'disabled' : ''}>Use device code instead</button>
          <button type="button" class="chatgpt-btn chatgpt-btn-danger" id="chatgpt-cancel-btn" ${chatgptBusy ? 'disabled' : ''}>Cancel sign-in</button>
        </div>
        <p class="chatgpt-poll-line" role="status"><span class="chatgpt-pulse" aria-hidden="true"></span>Waiting for you to finish signing in… Checking automatically every 2 seconds.</p>
      </div>`;
    } else {
      const codeText = cg.code ? escapeHtml(cg.code) : 'Preparing code…';
      const openLink = verifiedUrl === CHATGPT_DEVICE_URL
        ? `<a class="chatgpt-btn chatgpt-btn-primary" href="${CHATGPT_DEVICE_URL}" target="_blank" rel="noopener noreferrer">Open OpenAI Sign-In ↗</a>`
        : '';
      bodyHtml = `<div class="chatgpt-device-panel" aria-live="polite">
        <p class="chatgpt-device-label">Enter this one-time device code on the OpenAI sign-in page:</p>
        <output class="chatgpt-code-output" id="chatgpt-device-code" aria-label="ChatGPT device code">${codeText}</output>
        <div class="chatgpt-actions">
          <button type="button" class="chatgpt-btn" id="chatgpt-copy-code-btn" ${!cg.code ? 'disabled' : ''}>${chatgptCopied ? 'Copied!' : 'Copy code'}</button>
          ${openLink}
          <button type="button" class="chatgpt-btn chatgpt-btn-danger" id="chatgpt-cancel-btn" ${chatgptBusy ? 'disabled' : ''}>Cancel sign-in</button>
        </div>
        <p class="chatgpt-poll-line" role="status"><span class="chatgpt-pulse" aria-hidden="true"></span>Waiting for you to finish signing in… Checking automatically every 2 seconds.</p>
      </div>`;
    }
  } else if (connected) {
    const modelNote = cg.model ? ` Active model: ${cg.model}.` : '';
    const count = Number(cg.count) || 0;
    const countLine = count > 0 ? `${count} ChatGPT model${count === 1 ? '' : 's'} ready.` : 'Your ChatGPT account is ready.';
    bodyHtml = `<div class="chatgpt-device-panel">
      <p class="chatgpt-device-label">${escapeHtml(countLine + modelNote)}</p>
      <div class="chatgpt-actions">
        <button type="button" class="chatgpt-btn chatgpt-btn-primary" id="chatgpt-refresh-models-btn" ${chatgptBusy ? 'disabled' : ''}>Refresh models</button>
        <button type="button" class="chatgpt-btn chatgpt-btn-danger" id="chatgpt-disconnect-btn" ${chatgptBusy ? 'disabled' : ''}>Disconnect ChatGPT</button>
      </div>
    </div>`;
  } else {
    bodyHtml = `<div class="chatgpt-actions">
      <button type="button" class="chatgpt-btn chatgpt-btn-primary" id="chatgpt-connect-btn" ${!available || chatgptBusy ? 'disabled' : ''}>Sign in with ChatGPT</button>
      <button type="button" class="chatgpt-btn" id="chatgpt-refresh-status-btn" ${chatgptLoading || chatgptBusy ? 'disabled' : ''}>Refresh status</button>
    </div>
    ${!available ? `<p class="chatgpt-note" role="status">Native model-account sign-in is unavailable on the local Harness right now.</p>` : ''}`;
  }

  const upstreamErr = cg.error ? `<p class="chatgpt-status-msg is-error" role="alert">${escapeHtml(cg.error)}</p>` : '';
  const feedbackMsg = chatgptMessage
    ? `<p class="chatgpt-status-msg ${chatgptError ? 'is-error' : ''}" role="status">${escapeHtml(chatgptMessage)}</p>`
    : '';

  return `<article class="chatgpt-hero-card">
    <div class="chatgpt-head">
      <div>
        <span class="chatgpt-kicker">AI ENGINE · OPENAI ACCOUNT</span>
        <h2>Sign in with ChatGPT</h2>
      </div>
      <span class="chatgpt-badge ${badge.cls}">${escapeHtml(badge.label)}</span>
    </div>
    <p class="chatgpt-subtitle">Connect your ChatGPT account once on this PC to power Jarvis and your local workspace. Credentials stay encrypted on your machine and never touch browser storage.</p>
    ${bodyHtml}
    ${upstreamErr}
    ${feedbackMsg}
    <div class="chatgpt-shortcuts">
      <button type="button" class="chatgpt-btn" data-go="chat">Open Chat with Jarvis</button>
      <button type="button" class="chatgpt-btn" data-go="setup">Pair Tablet (QR Setup)</button>
    </div>
  </article>`;
}

function renderOpenCodeCard(status) {
  const oc = status?.opencode || {};
  const available = Boolean(status?.harnessLinked && status?.harnessReachable && status?.available);
  const connected = oc.connected === true;
  const count = Number(oc.count) || 0;
  const badgeText = connected ? `Connected · ${count} model${count === 1 ? '' : 's'}` : 'Optional';

  const innerHtml = connected
    ? `<p class="chatgpt-note">Your OpenCode Console API key is securely stored on the local PC Harness.</p>
       <div class="chatgpt-actions">
         <button type="button" class="chatgpt-btn chatgpt-btn-danger" id="opencode-disconnect-btn" ${!available || chatgptBusy ? 'disabled' : ''}>Disconnect OpenCode</button>
       </div>`
    : `<p class="chatgpt-note">Create a personal API key in the <a href="https://opencode.ai/auth" target="_blank" rel="noopener noreferrer">OpenCode Console ↗</a>. Usage may consume account credits.</p>
       <form class="chatgpt-opencode-form" id="opencode-connect-form">
         <label for="opencode-api-key">OpenCode Console API key</label>
         <input class="chatgpt-key-input" id="opencode-api-key" name="key" type="password" autocomplete="off" spellcheck="false" placeholder="Paste your personal API key" required ${!available || chatgptBusy ? 'disabled' : ''}>
         <div class="chatgpt-actions">
           <button type="submit" class="chatgpt-btn chatgpt-btn-primary" ${!available || chatgptBusy ? 'disabled' : ''}>Connect OpenCode</button>
         </div>
       </form>
       <p class="chatgpt-note">Submitted directly to your local PC Harness and cleared immediately from this form. Never stored in chat or browser storage.</p>`;

  return `<article class="chatgpt-card">
    <details class="chatgpt-opencode-details" ${connected ? 'open' : ''}>
      <summary>
        <span>OpenCode Console API key</span>
        <span class="chatgpt-badge ${connected ? 'is-connected' : ''}">${escapeHtml(badgeText)}</span>
      </summary>
      <div class="chatgpt-opencode-body">${innerHtml}</div>
    </details>
  </article>`;
}

function renderChatGptBody() {
  if (!state.paired) {
    return `<div class="chatgpt-owner-notice">Approve this browser first to configure ChatGPT sign-in.</div>`;
  }
  if (!state.auth?.owner) {
    return `<div class="chatgpt-owner-notice">
      <strong>PC Owner Browser Required.</strong><br>
      To sign in with ChatGPT or manage model API keys securely, open <code>https://localhost:18761/#chatgpt</code> directly on your Windows PC.
      <div class="chatgpt-shortcuts">
        <button type="button" class="chatgpt-btn" data-go="chat">Open Chat with Jarvis</button>
        <button type="button" class="chatgpt-btn" data-go="setup">Pair Tablet (QR Setup)</button>
      </div>
    </div>`;
  }
  return `${renderChatGptHero(chatgptData)}${renderOpenCodeCard(chatgptData)}`;
}

function chatgptSignInScreen() {
  return `<section class="chatgpt-shell" id="chatgpt-root" aria-live="polite">${renderChatGptBody()}</section>`;
}

function paintChatGptSignIn() {
  const root = document.querySelector('#chatgpt-root');
  if (!root || state.page !== 'chatgpt') return;
  const detailsOpen = root.querySelector('.chatgpt-opencode-details')?.open || false;
  root.innerHTML = renderChatGptBody();
  const nextDetails = root.querySelector('.chatgpt-opencode-details');
  if (nextDetails && detailsOpen) nextDetails.open = true;
}

function scheduleChatGptPoll() {
  clearTimeout(chatgptTimer);
  chatgptTimer = null;
  if (!state.paired || !state.auth?.owner || state.page !== 'chatgpt' || document.visibilityState !== 'visible') {
    return;
  }
  if (chatgptData?.chatgpt?.pending === true && !chatgptBusy) {
    chatgptTimer = setTimeout(() => refreshChatGptSignIn(true), 2000);
  }
}

async function refreshChatGptSignIn(silent = false) {
  if (!state.paired || !state.auth?.owner || state.page !== 'chatgpt') return;
  const epoch = chatgptEpoch;
  if (!silent) {
    chatgptLoading = true;
    paintChatGptSignIn();
  }
  try {
    const prevPending = chatgptData?.chatgpt?.pending === true;
    const next = await api('/api/setup/chatgpt');
    if (epoch !== chatgptEpoch || !state.paired || state.page !== 'chatgpt') return;
    chatgptData = next;
    if (silent && chatgptError) {
      chatgptError = false;
      chatgptMessage = '';
    }
    if (prevPending && next?.chatgpt?.pending !== true && next?.chatgpt?.connected === true) {
      chatgptError = false;
      chatgptMessage = 'ChatGPT connected. Your AI engine is ready!';
      toast('ChatGPT connected.');
    }
  } catch (error) {
    if (epoch === chatgptEpoch) {
      chatgptError = true;
      chatgptMessage = error.message;
    }
  } finally {
    if (epoch === chatgptEpoch) {
      chatgptLoading = false;
      paintChatGptSignIn();
      scheduleChatGptPoll();
    }
  }
}

async function sendChatGptAction(action, mode = undefined) {
  if (!state.auth?.owner || chatgptBusy) return;
  const epoch = chatgptEpoch;
  clearTimeout(chatgptTimer);
  chatgptTimer = null;
  chatgptBusy = true;
  chatgptCopied = false;
  chatgptError = false;
  chatgptMessage = action === 'connect'
    ? (mode === 'device' ? 'Starting OpenAI device sign-in…' : 'Starting ChatGPT sign-in…')
    : action === 'cancel' ? 'Cancelling sign-in…'
    : action === 'disconnect' ? 'Disconnecting ChatGPT…'
    : 'Refreshing models…';
  paintChatGptSignIn();
  try {
    const body = mode ? { action, mode } : { action };
    const next = await api('/api/setup/chatgpt', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    if (epoch !== chatgptEpoch) return;
    chatgptData = next;
    chatgptError = false;
    if (
      action === 'connect'
      && next?.chatgpt?.pending === true
      && next?.chatgpt?.mode === 'browser'
      && isVerifiedOpenAiUrl(next?.chatgpt?.url)
    ) {
      window.open(next.chatgpt.url, '_blank', 'noopener,noreferrer');
      chatgptMessage = 'Opened ChatGPT sign-in in a new tab — no code needed.';
    } else {
      chatgptMessage = action === 'connect' ? 'Enter the code above on the OpenAI sign-in page.'
        : action === 'cancel' ? 'Sign-in cancelled.'
        : action === 'disconnect' ? 'ChatGPT disconnected.'
        : 'Models refreshed.';
    }
  } catch (error) {
    if (epoch === chatgptEpoch) {
      chatgptError = true;
      chatgptMessage = error.message;
      toast(error.message);
    }
  } finally {
    if (epoch === chatgptEpoch) {
      chatgptBusy = false;
      paintChatGptSignIn();
      scheduleChatGptPoll();
    }
  }
}

async function sendOpenCodeAction(action, key = undefined) {
  if (!state.auth?.owner || chatgptBusy) return;
  const epoch = chatgptEpoch;
  chatgptBusy = true;
  chatgptError = false;
  chatgptMessage = action === 'connect' ? 'Saving OpenCode key to your local Harness…' : 'Disconnecting OpenCode…';
  paintChatGptSignIn();
  try {
    const payload = action === 'connect' ? { action, key } : { action };
    const next = await api('/api/setup/opencode', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    if (epoch !== chatgptEpoch) return;
    chatgptData = next;
    chatgptError = false;
    chatgptMessage = action === 'connect' ? 'OpenCode connected.' : 'OpenCode disconnected.';
    toast(chatgptMessage);
  } catch (error) {
    if (epoch === chatgptEpoch) {
      chatgptError = true;
      chatgptMessage = error.message;
      toast(error.message);
    }
  } finally {
    if (epoch === chatgptEpoch) {
      chatgptBusy = false;
      paintChatGptSignIn();
      scheduleChatGptPoll();
    }
  }
}

function mountChatGptSignIn() {
  clearTimeout(chatgptTimer);
  chatgptTimer = null;
  if (state.page !== 'chatgpt' || !state.paired || !state.auth?.owner) return;
  refreshChatGptSignIn(false);
}

document.addEventListener('click', async (event) => {
  const root = event.target.closest('#chatgpt-root');
  if (!root) return;

  if (event.target.closest('#chatgpt-connect-btn')) {
    await sendChatGptAction('connect');
    return;
  }
  if (event.target.closest('#chatgpt-device-fallback-btn')) {
    await sendChatGptAction('connect', 'device');
    return;
  }
  if (event.target.closest('#chatgpt-cancel-btn')) {
    await sendChatGptAction('cancel');
    return;
  }
  if (event.target.closest('#chatgpt-disconnect-btn')) {
    await sendChatGptAction('disconnect');
    return;
  }
  if (event.target.closest('#chatgpt-refresh-models-btn')) {
    await sendChatGptAction('refresh');
    return;
  }
  if (event.target.closest('#chatgpt-refresh-status-btn')) {
    await refreshChatGptSignIn(false);
    return;
  }
  if (event.target.closest('#opencode-disconnect-btn')) {
    await sendOpenCodeAction('disconnect');
    return;
  }
  if (event.target.closest('#chatgpt-copy-code-btn')) {
    const code = chatgptData?.chatgpt?.code || '';
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      chatgptCopied = true;
      toast('Device code copied.');
      paintChatGptSignIn();
    } catch {
      toast('Copy unavailable. Select and copy the code above.');
    }
  }
});

document.addEventListener('submit', async (event) => {
  if (event.target.id !== 'opencode-connect-form') return;
  event.preventDefault();
  const input = document.querySelector('#opencode-api-key');
  const submitted = (input?.value || '').trim();
  if (input) input.value = '';
  if (!submitted) return;
  await sendOpenCodeAction('connect', submitted);
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') {
    clearTimeout(chatgptTimer);
    chatgptTimer = null;
  } else if (state.page === 'chatgpt' && state.paired && state.auth?.owner) {
    refreshChatGptSignIn(true);
  }
});
