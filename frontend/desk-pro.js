// Phase 2 desk intelligence: Visual Macro Deck, OBS Studio Control, and Approvals Bridge.
const MACRO_MEDIA_OPTIONS = [
  ['play-pause', 'Play / pause'],
  ['next', 'Next track'],
  ['previous', 'Previous track'],
  ['mute', 'Mute / unmute'],
  ['volume-up', 'Volume up'],
  ['volume-down', 'Volume down'],
];
const OBS_ACTION_LABELS = {
  'start-stream': 'Start stream',
  'stop-stream': 'Stop stream',
  'start-record': 'Start recording',
  'stop-record': 'Stop recording',
};

let macrosState = [];
let obsState = null;
let macroReceipt = null;
let obsConfirmState = null;
let obsConfirmTimer = null;
let deskProPending = false;
let builderSteps = [{type: 'media', target: 'play-pause'}];
let approvalsState = null;
let approvalsPolling = false;
let approvalsTimer = null;
let approvalsEpoch = 0;

function resetDeskPro() {
  approvalsEpoch++;
  clearTimeout(approvalsTimer);
  clearTimeout(obsConfirmTimer);
  approvalsState = null;
  obsConfirmState = null;
  macroReceipt = null;
  obsState = null;
  macrosState = [];
  updateApprovalsBadge(0);
}

function updateApprovalsBadge(count) {
  const badge = document.querySelector('#approvals-badge');
  if (!badge) return;
  const safe = Number.isInteger(count) && count > 0 ? count : 0;
  badge.textContent = String(safe);
  badge.hidden = safe === 0;
}

function ambientSceneOptions() {
  if (typeof ambientScenes === 'object' && ambientScenes) {
    return Object.entries(ambientScenes).map(([id, scene]) => [id, scene.name || id]);
  }
  return [];
}

function defaultStepForType(type) {
  if (type === 'delay') return {type, ms: 500};
  if (type === 'launch_app') return {type, target: state.apps[0]?.id || ''};
  if (type === 'ambient') return {type, target: ambientSceneOptions()[0]?.[0] || ''};
  if (type === 'obs_scene') return {type, target: obsState?.scenes?.[0] || ''};
  return {type: 'media', target: 'play-pause'};
}

function macroStepSummary(step) {
  if (step.type === 'delay') return `Wait ${step.ms}ms`;
  if (step.type === 'launch_app') {
    const app = state.apps.find(a => a.id === step.target);
    return `App: ${app ? app.name : step.target}`;
  }
  if (step.type === 'ambient') return `Scene: ${step.target}`;
  if (step.type === 'obs_scene') return `OBS: ${step.target}`;
  return `Media: ${step.target}`;
}

function renderBuilderStepTarget(step, idx) {
  if (step.type === 'delay') {
    return `<input type="number" min="100" max="5000" step="100" data-builder-ms="${idx}" value="${escapeHtml(step.ms ?? 500)}" aria-label="Delay milliseconds">`;
  }
  if (step.type === 'media') {
    return `<select data-builder-target="${idx}" aria-label="Media action">${MACRO_MEDIA_OPTIONS.map(([id, label]) => `<option value="${id}" ${step.target === id ? 'selected' : ''}>${escapeHtml(label)}</option>`).join('')}</select>`;
  }
  if (step.type === 'launch_app') {
    const options = state.apps.length
      ? state.apps.map(app => `<option value="${escapeHtml(app.id)}" ${step.target === app.id ? 'selected' : ''}>${escapeHtml(app.name)}</option>`).join('')
      : '<option value="">No registered apps</option>';
    return `<select data-builder-target="${idx}" aria-label="Registered app">${options}</select>`;
  }
  if (step.type === 'ambient') {
    const scenes = ambientSceneOptions();
    const options = scenes.length
      ? scenes.map(([id, label]) => `<option value="${escapeHtml(id)}" ${step.target === id ? 'selected' : ''}>${escapeHtml(label)}</option>`).join('')
      : '<option value="">No ambient scenes</option>';
    return `<select data-builder-target="${idx}" aria-label="Ambient scene">${options}</select>`;
  }
  return `<input type="text" maxlength="80" data-builder-target="${idx}" value="${escapeHtml(step.target || '')}" placeholder="OBS scene name" aria-label="OBS scene name">`;
}

function renderBuilderRows() {
  return builderSteps.map((step, idx) => `
    <div class="builder-step-row">
      <select data-builder-type="${idx}" aria-label="Step type">
        <option value="launch_app" ${step.type === 'launch_app' ? 'selected' : ''}>Launch app</option>
        <option value="media" ${step.type === 'media' ? 'selected' : ''}>Media control</option>
        <option value="ambient" ${step.type === 'ambient' ? 'selected' : ''}>Ambient scene</option>
        <option value="obs_scene" ${step.type === 'obs_scene' ? 'selected' : ''}>OBS scene</option>
        <option value="delay" ${step.type === 'delay' ? 'selected' : ''}>Delay (ms)</option>
      </select>
      ${renderBuilderStepTarget(step, idx)}
      <button type="button" class="desk-pro-btn builder-step-remove" data-builder-remove="${idx}" aria-label="Remove step" ${builderSteps.length <= 1 ? 'disabled' : ''}>×</button>
    </div>
  `).join('');
}

function macrosScreen() {
  return `<section class="desk-pro-surface">
    <div class="desk-pro-grid">
      <article class="desk-pro-card">
        <div class="desk-pro-head">
          <div>
            <span class="surface-overline">ONE-TAP AUTOMATION</span>
            <h2>Macro deck</h2>
          </div>
          <button type="button" class="desk-pro-btn desk-pro-btn-sm" data-macros-refresh>Refresh</button>
        </div>
        <div id="macro-deck-list"></div>
        <div id="macro-receipt-box"></div>
      </article>
      <article class="desk-pro-card">
        <div class="desk-pro-head">
          <div>
            <span class="surface-overline">LOCAL WEBSOCKET V5</span>
            <h2>OBS Studio</h2>
          </div>
          <button type="button" class="desk-pro-btn desk-pro-btn-sm" data-obs-refresh>Refresh</button>
        </div>
        <div id="obs-status-box"></div>
      </article>
      ${state.auth?.owner ? `
      <article class="desk-pro-card desk-pro-card-full">
        <div class="desk-pro-head">
          <div>
            <span class="surface-overline">OWNER ONLY · NO SHELL</span>
            <h3>Macro builder</h3>
          </div>
          <button type="button" class="desk-pro-btn desk-pro-btn-sm" id="macro-add-step">Add step</button>
        </div>
        <p class="desk-pro-note">Combine up to 8 allowlisted actions: registered apps, media keys, ambient scenes, OBS scenes, or delays (100–5000 ms).</p>
        <form id="macro-builder-form" class="macro-builder-form" autocomplete="off">
          <label class="desk-pro-field">Macro name
            <input id="macro-name" maxlength="60" placeholder="Stream start" required>
          </label>
          <div id="macro-builder-steps" class="builder-steps">${renderBuilderRows()}</div>
          <div class="desk-pro-actions">
            <button type="submit" class="desk-pro-btn desk-pro-btn-primary">Save macro</button>
          </div>
        </form>
      </article>` : `
      <article class="desk-pro-card desk-pro-card-full">
        <p class="desk-pro-note">Create or delete macros from the approved PC browser at https://localhost:18761/#macros.</p>
      </article>`}
    </div>
  </section>`;
}

function paintMacros() {
  const list = document.querySelector('#macro-deck-list');
  if (!list) return;
  if (!macrosState.length) {
    list.innerHTML = '<p class="desk-pro-empty">No macros saved yet. Use the builder on your PC to create one.</p>';
  } else {
    list.innerHTML = `<div class="macro-deck-grid">${macrosState.map(macro => `
      <div class="macro-card">
        <div class="macro-card-top">
          <strong>${escapeHtml(macro.name)}</strong>
          <span class="macro-step-tag">${macro.steps.length} step${macro.steps.length === 1 ? '' : 's'}</span>
        </div>
        <div class="macro-step-tags">${macro.steps.map(step => `<span class="macro-step-tag">${escapeHtml(macroStepSummary(step))}</span>`).join('')}</div>
        <div class="macro-card-actions">
          <button type="button" class="desk-pro-btn desk-pro-btn-primary desk-pro-btn-sm" data-macro-run="${escapeHtml(macro.id)}" ${deskProPending ? 'disabled' : ''}>Run</button>
          ${state.auth?.owner ? `<button type="button" class="desk-pro-btn desk-pro-btn-danger desk-pro-btn-sm" data-macro-delete="${escapeHtml(macro.id)}" ${deskProPending ? 'disabled' : ''}>Delete</button>` : ''}
        </div>
      </div>`).join('')}</div>`;
  }
  const receiptBox = document.querySelector('#macro-receipt-box');
  if (!receiptBox) return;
  if (!macroReceipt) {
    receiptBox.innerHTML = '';
    return;
  }
  receiptBox.innerHTML = `<div class="macro-receipt">
    <h4>Last run · ${escapeHtml(macroReceipt.name)} · ${macroReceipt.ok ? 'All steps complete' : 'Finished with issues'}</h4>
    <div class="macro-receipt-list">${(macroReceipt.steps || []).map(step => `
      <div class="macro-receipt-row ${step.ok ? 'macro-receipt-ok' : 'macro-receipt-fail'}">
        <span>${escapeHtml(step.type)} ${step.target ? '· ' + escapeHtml(step.target) : ''}</span>
        <span>${escapeHtml(step.message)}</span>
      </div>`).join('')}</div>
  </div>`;
}

function paintObs() {
  const box = document.querySelector('#obs-status-box');
  if (!box) return;
  const obs = obsState;
  const connected = !!obs?.connected;
  const streamAction = obs?.streaming ? 'stop-stream' : 'start-stream';
  const recordAction = obs?.recording ? 'stop-record' : 'start-record';
  const confirmHtml = obsConfirmState ? `
    <div class="obs-confirm-banner" role="alert">
      <p>Confirm <strong>${escapeHtml(OBS_ACTION_LABELS[obsConfirmState.action] || obsConfirmState.action)}</strong>? This confirmation expires in 30 seconds.</p>
      <div class="desk-pro-actions">
        <button type="button" class="desk-pro-btn desk-pro-btn-danger desk-pro-btn-sm" data-obs-confirm-exec ${deskProPending ? 'disabled' : ''}>Confirm</button>
        <button type="button" class="desk-pro-btn desk-pro-btn-sm" data-obs-confirm-cancel>Cancel</button>
      </div>
    </div>` : '';

  const ownerConfig = state.auth?.owner ? `
    <details class="obs-config-details">
      <summary>Connection settings (loopback only)</summary>
      <form id="obs-config-form" class="obs-config-form" autocomplete="off">
        <div class="obs-config-row">
          <label class="desk-pro-field">Host
            <select id="obs-host">
              <option value="127.0.0.1" ${(!obs || obs.host === '127.0.0.1') ? 'selected' : ''}>127.0.0.1</option>
              <option value="localhost" ${obs?.host === 'localhost' ? 'selected' : ''}>localhost</option>
            </select>
          </label>
          <label class="desk-pro-field">Port
            <input id="obs-port" type="number" min="1024" max="65535" value="${escapeHtml(obs?.port ?? 4455)}" required>
          </label>
        </div>
        <label class="desk-pro-field">WebSocket password (leave blank to keep current)
          <input id="obs-password" type="password" autocomplete="off" spellcheck="false" placeholder="DPAPI-encrypted on Windows">
        </label>
        <div class="desk-pro-actions">
          <button type="submit" class="desk-pro-btn desk-pro-btn-sm">Save OBS settings</button>
        </div>
      </form>
    </details>` : '';

  box.innerHTML = `
    <div class="obs-status-pills">
      <span class="obs-pill ${connected ? 'obs-pill-ok' : 'obs-pill-off'}">${connected ? 'Connected' : 'Disconnected'}</span>
      <span class="obs-pill ${obs?.streaming ? 'obs-pill-live' : 'obs-pill-off'}">${obs?.streaming ? 'Live' : 'Not streaming'}</span>
      <span class="obs-pill ${obs?.recording ? 'obs-pill-rec' : 'obs-pill-off'}">${obs?.recording ? 'Recording' : 'Not recording'}</span>
      ${obs?.currentScene ? `<span class="obs-pill">${escapeHtml(obs.currentScene)}</span>` : ''}
    </div>
    ${!connected && obs?.error ? `<p class="desk-pro-note">${escapeHtml(obs.error)}</p>` : ''}
    ${connected && obs.scenes?.length ? `<div class="obs-scenes">${obs.scenes.map(scene => `<button type="button" class="obs-scene-btn ${scene === obs.currentScene ? 'obs-scene-active' : ''}" data-obs-scene="${escapeHtml(scene)}" ${deskProPending ? 'disabled' : ''}>${escapeHtml(scene)}</button>`).join('')}</div>` : '<p class="desk-pro-empty">Start OBS Studio with WebSocket server enabled on localhost to switch scenes.</p>'}
    <div class="desk-pro-actions">
      <button type="button" class="desk-pro-btn desk-pro-btn-sm ${obs?.streaming ? 'desk-pro-btn-danger' : ''}" data-obs-action="${streamAction}" ${!connected || deskProPending ? 'disabled' : ''}>${OBS_ACTION_LABELS[streamAction]}</button>
      <button type="button" class="desk-pro-btn desk-pro-btn-sm ${obs?.recording ? 'desk-pro-btn-danger' : ''}" data-obs-action="${recordAction}" ${!connected || deskProPending ? 'disabled' : ''}>${OBS_ACTION_LABELS[recordAction]}</button>
    </div>
    ${confirmHtml}
    ${ownerConfig}`;
}

async function loadMacros() {
  if (!state.paired) return;
  try {
    const body = await api('/api/macros', {signal: AbortSignal.timeout(4000)});
    macrosState = Array.isArray(body.macros) ? body.macros : [];
    paintMacros();
  } catch (error) {
    if (state.page === 'macros') toast(error.message);
  }
}

async function loadObs() {
  if (!state.paired) return;
  try {
    obsState = await api('/api/obs/status', {signal: AbortSignal.timeout(4000)});
    paintObs();
  } catch (error) {
    obsState = {connected: false, error: error.message, scenes: []};
    paintObs();
  }
}

function mountMacros() {
  if (state.page !== 'macros' || !state.paired) return;
  paintMacros();
  paintObs();
  loadMacros();
  loadObs();
}

function approvalsScreen() {
  return `<section class="desk-pro-surface">
    <article class="desk-pro-card">
      <div class="desk-pro-head">
        <div>
          <span class="surface-overline">PERSONAL AGENT HARNESS</span>
          <h2>Desk approvals & briefing</h2>
        </div>
        <div class="desk-pro-actions">
          <button type="button" class="desk-pro-btn desk-pro-btn-primary desk-pro-btn-sm" id="desk-morning-brief" ${deskProPending ? 'disabled' : ''}>Run Morning Desk Briefing</button>
          <button type="button" class="desk-pro-btn desk-pro-btn-sm" data-approvals-refresh>Refresh</button>
        </div>
      </div>
      <p id="approvals-status" class="desk-pro-note" role="status">Checking pending approvals…</p>
      <div id="approvals-list" class="approvals-list"></div>
    </article>
  </section>`;
}

function paintApprovals() {
  const statusEl = document.querySelector('#approvals-status');
  const listEl = document.querySelector('#approvals-list');
  if (!statusEl || !listEl) return;
  if (location.protocol !== 'https:') {
    statusEl.textContent = 'Approvals require HTTPS. Open the secure dashboard URL to review actions.';
    listEl.innerHTML = '';
    return;
  }
  const data = approvalsState;
  if (!data) {
    statusEl.textContent = 'Checking pending approvals…';
    listEl.innerHTML = '';
    return;
  }
  if (!data.ready) {
    statusEl.textContent = data.reason || 'Connect the Personal Agent Harness on the PC.';
    listEl.innerHTML = '<p class="desk-pro-empty">Approvals are paused until the Harness is connected and the PC is unlocked.</p>';
    return;
  }
  const pending = data.pending || [];
  statusEl.textContent = pending.length
    ? `${pending.length} pending action${pending.length === 1 ? '' : 's'} waiting for your review.`
    : 'All clear, sir. No actions waiting for approval.';
  if (!pending.length) {
    listEl.innerHTML = '<p class="desk-pro-empty">When your Personal Agent requests permission for an action, it will appear here for one-tap review.</p>';
    return;
  }
  listEl.innerHTML = pending.map(item => {
    const expires = item.expiresAt ? new Date(item.expiresAt).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '';
    const shortDigest = item.digest ? item.digest.slice(0, 12) : '—';
    return `<article class="approval-card">
      <div class="approval-top">
        <span class="approval-tool">${escapeHtml(item.tool)}</span>
        <div class="approval-meta">
          <span>Digest ${escapeHtml(shortDigest)}</span>
          ${expires ? `<span>Expires ${escapeHtml(expires)}</span>` : ''}
        </div>
      </div>
      <p class="approval-summary">${escapeHtml(item.summary)}</p>
      ${item.preview ? `<pre class="approval-preview">${escapeHtml(item.preview)}</pre>` : ''}
      <div class="approval-actions">
        <button type="button" class="desk-pro-btn desk-pro-btn-primary" data-approval-decision="approve" data-approval-id="${escapeHtml(item.id)}" data-approval-digest="${escapeHtml(item.digest)}" ${deskProPending || !item.digest ? 'disabled' : ''}>Approve</button>
        <button type="button" class="desk-pro-btn desk-pro-btn-danger" data-approval-decision="reject" data-approval-id="${escapeHtml(item.id)}" data-approval-digest="${escapeHtml(item.digest)}" ${deskProPending || !item.digest ? 'disabled' : ''}>Reject</button>
      </div>
    </article>`;
  }).join('');
}

async function refreshApprovals(force = false) {
  if (!state.paired || location.protocol !== 'https:' || document.visibilityState !== 'visible') {
    if (location.protocol !== 'https:') updateApprovalsBadge(0);
    return;
  }
  if (approvalsPolling && !force) return;
  approvalsPolling = true;
  const epoch = approvalsEpoch;
  try {
    const data = await api('/api/desk/approvals', {signal: AbortSignal.timeout(4000)});
    if (!state.paired || epoch !== approvalsEpoch) return;
    approvalsState = data;
    updateApprovalsBadge(data.ready ? (data.pending?.length || 0) : 0);
    paintApprovals();
  } catch (error) {
    if (epoch !== approvalsEpoch) return;
    if (state.page === 'approvals') {
      approvalsState = {ready: false, reason: error.message, pending: []};
      paintApprovals();
    }
    updateApprovalsBadge(0);
  } finally {
    approvalsPolling = false;
  }
}

function mountApprovals() {
  clearTimeout(approvalsTimer);
  if (state.page !== 'approvals' || !state.paired) return;
  paintApprovals();
  refreshApprovals(true);
  const epoch = approvalsEpoch;
  const tick = () => {
    if (state.page !== 'approvals' || !state.paired || epoch !== approvalsEpoch) return;
    refreshApprovals();
    approvalsTimer = setTimeout(tick, 5000);
  };
  approvalsTimer = setTimeout(tick, 5000);
}

setInterval(() => {
  if (state.paired && location.protocol === 'https:' && document.visibilityState === 'visible') {
    refreshApprovals();
  }
}, 15000);

document.addEventListener('change', event => {
  const target = event.target;
  if (target.dataset.builderType !== undefined) {
    const idx = Number(target.dataset.builderType);
    builderSteps[idx] = defaultStepForType(target.value);
    const wrap = document.querySelector('#macro-builder-steps');
    if (wrap) wrap.innerHTML = renderBuilderRows();
    return;
  }
  if (target.dataset.builderTarget !== undefined) {
    const idx = Number(target.dataset.builderTarget);
    builderSteps[idx].target = target.value;
    return;
  }
  if (target.dataset.builderMs !== undefined) {
    const idx = Number(target.dataset.builderMs);
    builderSteps[idx].ms = Math.max(100, Math.min(5000, Number(target.value) || 500));
  }
});

document.addEventListener('submit', async event => {
  if (event.target.id === 'macro-builder-form') {
    event.preventDefault();
    if (deskProPending) return;
    const nameInput = document.querySelector('#macro-name');
    const name = nameInput?.value.trim() || '';
    if (!name) return;
    const steps = builderSteps.map(step => step.type === 'delay'
      ? {type: 'delay', ms: Math.max(100, Math.min(5000, Math.round(Number(step.ms) || 500)))}
      : {type: step.type, target: (step.target || '').trim()});
    deskProPending = true;
    try {
      await api('/api/macros', {method: 'POST', body: JSON.stringify({name, steps})});
      nameInput.value = '';
      builderSteps = [{type: 'media', target: 'play-pause'}];
      const wrap = document.querySelector('#macro-builder-steps');
      if (wrap) wrap.innerHTML = renderBuilderRows();
      toast('Macro saved.');
      await loadMacros();
    } catch (error) {
      toast(error.message);
    } finally {
      deskProPending = false;
      paintMacros();
    }
    return;
  }
  if (event.target.id === 'obs-config-form') {
    event.preventDefault();
    if (deskProPending) return;
    const host = document.querySelector('#obs-host')?.value || '127.0.0.1';
    const port = Number(document.querySelector('#obs-port')?.value || 4455);
    const pwEl = document.querySelector('#obs-password');
    const body = {host, port};
    if (pwEl && pwEl.value.trim()) body.password = pwEl.value;
    deskProPending = true;
    try {
      obsState = await api('/api/obs/config', {method: 'PUT', body: JSON.stringify(body)});
      if (pwEl) pwEl.value = '';
      toast('OBS settings saved.');
      paintObs();
    } catch (error) {
      toast(error.message);
    } finally {
      deskProPending = false;
      paintObs();
    }
  }
});

document.addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button) return;
  try {
    if (button.hasAttribute('data-macros-refresh')) { await loadMacros(); return; }
    if (button.hasAttribute('data-obs-refresh')) { await loadObs(); return; }
    if (button.hasAttribute('data-approvals-refresh')) { await refreshApprovals(true); return; }
    if (button.id === 'macro-add-step') {
      if (builderSteps.length >= 8) { toast('A macro can have up to 8 steps.'); return; }
      builderSteps.push({type: 'media', target: 'play-pause'});
      const wrap = document.querySelector('#macro-builder-steps');
      if (wrap) wrap.innerHTML = renderBuilderRows();
      return;
    }
    if (button.dataset.builderRemove !== undefined) {
      const idx = Number(button.dataset.builderRemove);
      if (builderSteps.length <= 1) return;
      builderSteps.splice(idx, 1);
      const wrap = document.querySelector('#macro-builder-steps');
      if (wrap) wrap.innerHTML = renderBuilderRows();
      return;
    }
    if (button.dataset.macroRun) {
      if (deskProPending) return;
      deskProPending = true; paintMacros();
      try {
        macroReceipt = await api(`/api/macros/${encodeURIComponent(button.dataset.macroRun)}/run`, {method: 'POST'});
        toast(macroReceipt.ok ? `Ran ${macroReceipt.name}.` : `${macroReceipt.name} finished with issues.`);
      } finally {
        deskProPending = false; paintMacros();
      }
      return;
    }
    if (button.dataset.macroDelete) {
      if (deskProPending || !confirm('Delete this macro?')) return;
      deskProPending = true; paintMacros();
      try {
        await api(`/api/macros/${encodeURIComponent(button.dataset.macroDelete)}`, {method: 'DELETE'});
        toast('Macro deleted.');
        await loadMacros();
      } finally {
        deskProPending = false; paintMacros();
      }
      return;
    }
    if (button.dataset.obsScene) {
      if (deskProPending) return;
      deskProPending = true; paintObs();
      try {
        const res = await api('/api/obs/scene', {method: 'POST', body: JSON.stringify({sceneName: button.dataset.obsScene})});
        toast(res.message);
        await loadObs();
      } finally {
        deskProPending = false; paintObs();
      }
      return;
    }
    if (button.dataset.obsAction) {
      if (deskProPending) return;
      deskProPending = true; paintObs();
      try {
        const confirmed = await api('/api/obs/confirm', {method: 'POST', body: JSON.stringify({action: button.dataset.obsAction})});
        obsConfirmState = confirmed;
        clearTimeout(obsConfirmTimer);
        obsConfirmTimer = setTimeout(() => { obsConfirmState = null; paintObs(); }, 30000);
      } finally {
        deskProPending = false; paintObs();
      }
      return;
    }
    if (button.hasAttribute('data-obs-confirm-cancel')) {
      clearTimeout(obsConfirmTimer);
      obsConfirmState = null;
      paintObs();
      return;
    }
    if (button.hasAttribute('data-obs-confirm-exec')) {
      if (deskProPending || !obsConfirmState) return;
      const pending = obsConfirmState;
      obsConfirmState = null;
      clearTimeout(obsConfirmTimer);
      deskProPending = true; paintObs();
      try {
        const res = await api('/api/obs/action', {method: 'POST', body: JSON.stringify({action: pending.action, nonce: pending.nonce})});
        toast(res.message);
        await loadObs();
      } finally {
        deskProPending = false; paintObs();
      }
      return;
    }
    if (button.id === 'desk-morning-brief') {
      if (deskProPending) return;
      deskProPending = true; button.disabled = true;
      try {
        const res = await api('/api/desk/morning-brief', {method: 'POST'});
        toast(res.message || 'Morning desk briefing requested.');
      } finally {
        deskProPending = false; button.disabled = false;
      }
      return;
    }
    if (button.dataset.approvalDecision) {
      if (deskProPending) return;
      const id = button.dataset.approvalId;
      const decision = button.dataset.approvalDecision;
      const expectedDigest = button.dataset.approvalDigest;
      deskProPending = true; paintApprovals();
      try {
        const res = await api(`/api/desk/approvals/${encodeURIComponent(id)}/decision`, {
          method: 'POST',
          body: JSON.stringify({decision, expectedDigest}),
        });
        toast(res.message || 'Decision sent.');
        await refreshApprovals(true);
      } finally {
        deskProPending = false; paintApprovals();
      }
    }
  } catch (error) {
    toast(error.message);
  }
});
