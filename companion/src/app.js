'use strict';

(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === 'object') {
    root.AetherDeckCompanion = api;
  }
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => api.initCompanionApp(), { once: true });
    } else {
      api.initCompanionApp();
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const STORAGE_KEY = 'aetherdeck_pc_origin';
  const DEFAULT_PORT = 18761;
  const CERT_SETUP_PORT = 18760;
  const ALLOWED_ROUTES = Object.freeze({
    home: '#home',
    approvals: '#approvals',
    setup: '#setup',
  });

  function isValidPort(portNumber) {
    return Number.isInteger(portNumber) && portNumber >= 1 && portNumber <= 65535;
  }

  function stripIpv6Brackets(hostname) {
    const value = String(hostname || '').trim();
    if (value.startsWith('[') && value.endsWith(']')) {
      return value.slice(1, -1);
    }
    return value;
  }

  function formatHostForUrl(hostname) {
    const bare = stripIpv6Brackets(hostname);
    return bare.includes(':') ? `[${bare}]` : bare;
  }

  function isValidIpv4(host) {
    const parts = host.split('.');
    if (parts.length !== 4) return false;
    return parts.every((part) => {
      if (!/^\d{1,3}$/.test(part)) return false;
      if (part.length > 1 && part.startsWith('0')) return false;
      const num = Number(part);
      return num >= 0 && num <= 255;
    });
  }

  function isValidHostname(host) {
    const lower = stripIpv6Brackets(host).toLowerCase();
    if (!lower) return false;
    if (lower.includes(':')) {
      return /^[0-9a-f:]+$/.test(lower);
    }
    if (/^\d+(\.\d+)*$/.test(lower)) {
      return isValidIpv4(lower);
    }
    if (lower.length > 253) return false;
    const labels = lower.split('.');
    return labels.every((label) => (
      label.length >= 1
      && label.length <= 63
      && /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label)
    ));
  }

  function isPrivateHost(hostname) {
    const bare = stripIpv6Brackets(hostname).toLowerCase();
    if (!bare) return false;
    if (bare === 'localhost') return true;
    if (bare.endsWith('.local')) {
      const prefix = bare.slice(0, -'.local'.length);
      return prefix.length > 0 && isValidHostname(prefix);
    }
    if (bare === '::1') return true;
    if (/^f[cd][0-9a-f]{2}:/i.test(bare) || /^f[cd][0-9a-f]{0,2}::/i.test(bare)) {
      return true;
    }
    if (!isValidIpv4(bare)) return false;
    const [a, b] = bare.split('.').map(Number);
    if (a === 10) return true;
    if (a === 127) return true;
    if (a === 192 && b === 168) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    return false;
  }

  function validatePcOrigin(rawInput, options = {}) {
    const defaultPort = options.defaultPort === undefined ? DEFAULT_PORT : Number(options.defaultPort);
    const allowNonPrivate = Boolean(options.allowNonPrivate);

    if (typeof rawInput !== 'string') {
      return { ok: false, error: 'Enter a valid HTTPS PC address.' };
    }
    const trimmed = rawInput.trim();
    if (!trimmed) {
      return { ok: false, error: 'Enter your PC host or HTTPS URL.' };
    }
    if (/[\s\\\u0000-\u001f\u007f]/.test(trimmed)) {
      return { ok: false, error: 'Host address must not contain whitespace, backslashes, or control characters.' };
    }
    if (!isValidPort(defaultPort)) {
      return { ok: false, error: 'Port must be an integer between 1 and 65535.' };
    }

    let candidate = trimmed;
    const hasScheme = /^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(candidate);
    if (hasScheme) {
      if (!/^https:\/\//i.test(candidate)) {
        return { ok: false, error: 'Only HTTPS origins are allowed for AetherDeck.' };
      }
    } else if (/^(http|https|ftp|file|javascript|data|vbscript|ws|wss|blob):/i.test(candidate)) {
      return { ok: false, error: 'Only HTTPS origins are allowed for AetherDeck.' };
    } else {
      const normalizedBare = candidate.replace(/\/$/, '');
      if (normalizedBare.includes('/') || normalizedBare.includes('?') || normalizedBare.includes('#')) {
        return { ok: false, error: 'Enter only the host or origin without paths, queries, or fragments.' };
      }
      if (normalizedBare.includes('@')) {
        return { ok: false, error: 'Embedded credentials are not allowed in the PC address.' };
      }
      const isBareIpv6 = normalizedBare.startsWith('[')
        ? /\]:\d+$/.test(normalizedBare)
        : normalizedBare.includes(':');
      if (normalizedBare.startsWith('[')) {
        candidate = isBareIpv6 ? `https://${candidate}` : `https://${normalizedBare}:${defaultPort}`;
      } else if (isBareIpv6) {
        candidate = `https://[${normalizedBare}]:${defaultPort}`;
      } else if (/:\d+$/.test(normalizedBare)) {
        candidate = `https://${candidate}`;
      } else if (normalizedBare.includes(':')) {
        return { ok: false, error: 'Enter a valid host and numeric port.' };
      } else {
        candidate = `https://${normalizedBare}:${defaultPort}`;
      }
    }

    const withoutScheme = candidate.slice('https://'.length);
    if (!withoutScheme || withoutScheme.includes('@')) {
      return { ok: false, error: 'Embedded credentials are not allowed in the PC address.' };
    }
    if (withoutScheme.includes('?') || withoutScheme.includes('#')) {
      return { ok: false, error: 'PC origin must not include query strings or URL fragments.' };
    }

    const slashIndex = withoutScheme.indexOf('/');
    if (slashIndex !== -1 && withoutScheme.slice(slashIndex) !== '/') {
      return { ok: false, error: 'PC origin must not include a path.' };
    }

    const authority = slashIndex === -1 ? withoutScheme : withoutScheme.slice(0, slashIndex);
    let rawHost = '';
    let explicitPort = null;
    if (authority.startsWith('[')) {
      const closeBracket = authority.indexOf(']');
      if (closeBracket === -1) {
        return { ok: false, error: 'Malformed IPv6 host address.' };
      }
      rawHost = authority.slice(1, closeBracket);
      const afterBracket = authority.slice(closeBracket + 1);
      if (afterBracket) {
        if (!/^:\d+$/.test(afterBracket)) {
          return { ok: false, error: 'Port must be numeric.' };
        }
        explicitPort = Number(afterBracket.slice(1));
      }
    } else if (authority.includes(':')) {
      const parts = authority.split(':');
      if (parts.length !== 2 || !/^\d+$/.test(parts[1])) {
        return { ok: false, error: 'Port must be numeric.' };
      }
      rawHost = parts[0];
      explicitPort = Number(parts[1]);
    } else {
      rawHost = authority;
    }

    if (!isValidHostname(rawHost)) {
      return { ok: false, error: 'Malformed host name or IP address.' };
    }

    if (explicitPort !== null && !isValidPort(explicitPort)) {
      return { ok: false, error: 'Port must be an integer between 1 and 65535.' };
    }

    let parsed;
    try {
      parsed = new URL(candidate);
    } catch {
      return { ok: false, error: 'Malformed host or URL.' };
    }

    if (parsed.protocol !== 'https:') {
      return { ok: false, error: 'Only HTTPS origins are allowed for AetherDeck.' };
    }
    if (parsed.username || parsed.password) {
      return { ok: false, error: 'Embedded credentials are not allowed in the PC address.' };
    }
    if (parsed.pathname !== '/' && parsed.pathname !== '') {
      return { ok: false, error: 'PC origin must not include a path.' };
    }
    if (parsed.search || parsed.hash) {
      return { ok: false, error: 'PC origin must not include query strings or URL fragments.' };
    }

    const bareHost = stripIpv6Brackets(parsed.hostname);
    if (!isValidHostname(bareHost)) {
      return { ok: false, error: 'Malformed host name or IP address.' };
    }

    const isPrivate = isPrivateHost(bareHost);
    if (!isPrivate && !allowNonPrivate) {
      return {
        ok: false,
        requiresNonPrivateConfirmation: true,
        host: bareHost,
        error: 'Non-private hosts require explicit confirmation before saving.',
      };
    }

    const effectivePort = explicitPort !== null ? explicitPort : 443;
    return {
      ok: true,
      origin: parsed.origin,
      host: bareHost,
      port: effectivePort,
      isPrivate,
    };
  }

  function buildDeepLink(origin, route, options = {}) {
    const hash = ALLOWED_ROUTES[route];
    if (!hash) {
      return null;
    }
    const validated = validatePcOrigin(origin, options);
    if (!validated.ok) {
      return null;
    }
    return `${validated.origin}/${hash}`;
  }

  function buildSetupCertUrl(hostOrOrigin) {
    const validated = validatePcOrigin(hostOrOrigin, { allowNonPrivate: true });
    if (!validated.ok) {
      return null;
    }
    return `http://${formatHostForUrl(validated.host)}:${CERT_SETUP_PORT}`;
  }

  function getCapacitorBridge() {
    if (typeof window === 'undefined') return null;
    const cap = window.Capacitor;
    if (!cap || typeof cap !== 'object') return null;
    const isNative = typeof cap.isNativePlatform === 'function' ? Boolean(cap.isNativePlatform()) : false;
    return {
      isNative,
      plugins: cap.Plugins && typeof cap.Plugins === 'object' ? cap.Plugins : {},
    };
  }

  function readSavedOrigin() {
    try {
      if (typeof localStorage === 'undefined') return '';
      const raw = localStorage.getItem(STORAGE_KEY) || '';
      if (!raw) return '';
      const check = validatePcOrigin(raw, { allowNonPrivate: true });
      return check.ok ? check.origin : '';
    } catch {
      return '';
    }
  }

  function saveOrigin(origin) {
    if (typeof localStorage === 'undefined') return;
    localStorage.setItem(STORAGE_KEY, origin);
  }

  function clearSavedOrigin() {
    if (typeof localStorage === 'undefined') return;
    localStorage.removeItem(STORAGE_KEY);
  }

  function navigateTo(url) {
    if (typeof window === 'undefined') return;
    const check = (() => {
      try {
        const parsed = new URL(url);
        const hashRoute = Object.keys(ALLOWED_ROUTES).find((k) => ALLOWED_ROUTES[k] === parsed.hash);
        if (!hashRoute) return null;
        return buildDeepLink(parsed.origin, hashRoute, { allowNonPrivate: true });
      } catch {
        return null;
      }
    })();
    if (check) {
      window.location.assign(check);
    }
  }

  async function notifyPendingApprovals(count, origin, options = {}) {
    const pendingCount = Number(count);
    if (!Number.isInteger(pendingCount) || pendingCount < 1) {
      return { sent: false, channel: 'none', reason: 'invalid-count' };
    }

    const allowNonPrivate = options.allowNonPrivate !== undefined ? Boolean(options.allowNonPrivate) : true;
    const targetUrl = buildDeepLink(origin, 'approvals', { allowNonPrivate });
    if (!targetUrl) {
      return { sent: false, channel: 'none', reason: 'invalid-origin' };
    }

    const title = pendingCount === 1
      ? 'AetherDeck approval needed'
      : `${pendingCount} AetherDeck approvals pending`;
    const body = pendingCount === 1
      ? 'Tap to review 1 pending Personal Agent Harness approval.'
      : `Tap to review ${pendingCount} pending Personal Agent Harness approvals.`;

    const cap = options.capacitor || getCapacitorBridge();
    const localNotifs = cap?.plugins?.LocalNotifications;
    if (localNotifs && typeof localNotifs.schedule === 'function') {
      try {
        if (typeof localNotifs.checkPermissions === 'function') {
          const perm = await localNotifs.checkPermissions();
          if (perm && perm.display !== 'granted' && typeof localNotifs.requestPermissions === 'function') {
            const requested = await localNotifs.requestPermissions();
            if (requested && requested.display !== 'granted') {
              return { sent: false, channel: 'capacitor', reason: 'permission-denied', targetUrl };
            }
          }
        }
        await localNotifs.schedule({
          notifications: [
            {
              id: Math.floor(Date.now() % 2147483000) || 1,
              title,
              body,
              extra: { targetUrl },
            },
          ],
        });
        return { sent: true, channel: 'capacitor', targetUrl };
      } catch {
        return { sent: false, channel: 'capacitor', reason: 'schedule-failed', targetUrl };
      }
    }

    const WebNotification = options.Notification || (typeof Notification !== 'undefined' ? Notification : null);
    if (WebNotification && WebNotification.permission === 'granted') {
      try {
        const notification = new WebNotification(title, {
          body,
          tag: 'aetherdeck-approvals',
          data: { targetUrl },
        });
        notification.onclick = () => {
          if (typeof window !== 'undefined' && typeof window.focus === 'function') {
            window.focus();
          }
          if (typeof options.onNavigate === 'function') {
            options.onNavigate(targetUrl);
          } else {
            navigateTo(targetUrl);
          }
        };
        return { sent: true, channel: 'web', targetUrl };
      } catch {
        return { sent: false, channel: 'web', reason: 'web-notification-failed', targetUrl };
      }
    }

    return { sent: false, channel: 'none', reason: 'unsupported-or-denied', targetUrl };
  }

  function initCompanionApp() {
    const runtimeBadge = document.getElementById('runtime-badge');
    const wakelockBadge = document.getElementById('wakelock-badge');
    const fullscreenBadge = document.getElementById('fullscreen-badge');
    const connectForm = document.getElementById('connect-form');
    const hostInput = document.getElementById('host-input');
    const portInput = document.getElementById('port-input');
    const nonPrivateCheckbox = document.getElementById('allow-non-private');
    const formError = document.getElementById('form-error');
    const formSuccess = document.getElementById('form-success');
    const forgetBtn = document.getElementById('forget-origin-btn');
    const savedOriginDisplay = document.getElementById('saved-origin-display');
    const launchHomeLink = document.getElementById('launch-home-link');
    const launchApprovalsLink = document.getElementById('launch-approvals-link');
    const launchSetupLink = document.getElementById('launch-setup-link');
    const certSetupLink = document.getElementById('cert-setup-link');
    const qrScanBtn = document.getElementById('qr-scan-btn');
    const qrPanel = document.getElementById('qr-panel');
    const qrVideo = document.getElementById('qr-video');
    const qrStatus = document.getElementById('qr-status');
    const qrStopBtn = document.getElementById('qr-stop-btn');
    const qrFallback = document.getElementById('qr-fallback');
    const toggleWakeLockBtn = document.getElementById('toggle-wakelock-btn');
    const toggleKioskBtn = document.getElementById('toggle-kiosk-btn');
    const kioskStatusText = document.getElementById('kiosk-status-text');
    const enableNotifBtn = document.getElementById('enable-notif-btn');
    const testNotifBtn = document.getElementById('test-notif-btn');
    const notifStatusText = document.getElementById('notif-status-text');

    if (!connectForm || !hostInput || !portInput) return;

    const cap = getCapacitorBridge();
    const isNative = Boolean(cap && cap.isNative);
    let currentOrigin = '';
    let wakeLockSentinel = null;
    let keepAwakeActive = false;
    let qrStream = null;
    let qrRafId = null;

    if (runtimeBadge) {
      runtimeBadge.textContent = isNative ? 'Capacitor Native' : 'Browser PWA';
      runtimeBadge.classList.toggle('badge-active', isNative);
    }

    function setMessage(target, text) {
      if (!target) return;
      if (text) {
        target.textContent = text;
        target.hidden = false;
      } else {
        target.textContent = '';
        target.hidden = true;
      }
    }

    function setLinkState(el, url, labelFallback) {
      if (!el) return;
      if (url) {
        el.href = url;
        el.classList.remove('is-disabled');
        el.removeAttribute('aria-disabled');
      } else {
        el.href = labelFallback;
        el.classList.add('is-disabled');
        el.setAttribute('aria-disabled', 'true');
      }
    }

    function renderOriginState(origin) {
      currentOrigin = origin;
      if (origin) {
        savedOriginDisplay.textContent = origin;
        const homeUrl = buildDeepLink(origin, 'home', { allowNonPrivate: true });
        const approvalsUrl = buildDeepLink(origin, 'approvals', { allowNonPrivate: true });
        const setupUrl = buildDeepLink(origin, 'setup', { allowNonPrivate: true });
        const certUrl = buildSetupCertUrl(origin);
        setLinkState(launchHomeLink, homeUrl, '#connect-heading');
        setLinkState(launchApprovalsLink, approvalsUrl, '#connect-heading');
        setLinkState(launchSetupLink, setupUrl, '#connect-heading');
        if (certSetupLink) {
          certSetupLink.textContent = certUrl || 'http://<HOST>:18760';
          setLinkState(certSetupLink, certUrl, '#cert-heading');
        }
        forgetBtn.disabled = false;
      } else {
        savedOriginDisplay.textContent = 'Not configured';
        setLinkState(launchHomeLink, null, '#connect-heading');
        setLinkState(launchApprovalsLink, null, '#connect-heading');
        setLinkState(launchSetupLink, null, '#connect-heading');
        if (certSetupLink) {
          certSetupLink.textContent = 'http://<HOST>:18760';
          setLinkState(certSetupLink, null, '#cert-heading');
        }
        forgetBtn.disabled = true;
      }
    }

    function updateLiveCertPreview() {
      if (currentOrigin) return;
      const preview = buildSetupCertUrl(hostInput.value.trim());
      if (certSetupLink) {
        certSetupLink.textContent = preview || 'http://<HOST>:18760';
        setLinkState(certSetupLink, preview, '#cert-heading');
      }
    }

    function paintKioskStatus() {
      if (wakelockBadge) {
        wakelockBadge.textContent = keepAwakeActive ? 'Wake lock: Active' : 'Wake lock: Idle';
        wakelockBadge.classList.toggle('badge-active', keepAwakeActive);
        wakelockBadge.classList.toggle('badge-muted', !keepAwakeActive);
      }
      if (toggleWakeLockBtn) {
        toggleWakeLockBtn.textContent = keepAwakeActive ? 'Allow Screen Sleep' : 'Keep Screen Awake';
      }
      const inFullscreen = Boolean(document.fullscreenElement) || isNative;
      if (fullscreenBadge) {
        fullscreenBadge.textContent = inFullscreen ? 'Kiosk: Fullscreen' : 'Kiosk: Windowed';
        fullscreenBadge.classList.toggle('badge-active', inFullscreen);
        fullscreenBadge.classList.toggle('badge-muted', !inFullscreen);
      }
      if (toggleKioskBtn) {
        toggleKioskBtn.textContent = document.fullscreenElement ? 'Exit Fullscreen' : 'Enter Fullscreen';
      }
    }

    async function enableWakeLock() {
      if (isNative && cap?.plugins?.KeepAwake?.keepAwake) {
        try {
          await cap.plugins.KeepAwake.keepAwake();
          keepAwakeActive = true;
          if (kioskStatusText) {
            kioskStatusText.textContent = 'Native Capacitor KeepAwake is active on this tablet.';
          }
          paintKioskStatus();
          return true;
        } catch {
          keepAwakeActive = false;
          if (kioskStatusText) {
            kioskStatusText.textContent = 'Native KeepAwake could not be acquired. Check tablet battery restrictions.';
          }
          paintKioskStatus();
          return false;
        }
      }

      if (navigator.wakeLock && typeof navigator.wakeLock.request === 'function') {
        try {
          if (wakeLockSentinel && !wakeLockSentinel.released) {
            keepAwakeActive = true;
            paintKioskStatus();
            return true;
          }
          wakeLockSentinel = await navigator.wakeLock.request('screen');
          keepAwakeActive = true;
          wakeLockSentinel.addEventListener('release', () => {
            keepAwakeActive = false;
            paintKioskStatus();
          }, { once: true });
          if (kioskStatusText) {
            kioskStatusText.textContent = 'Web Screen Wake Lock is active while this page stays visible.';
          }
          paintKioskStatus();
          return true;
        } catch {
          keepAwakeActive = false;
          if (kioskStatusText) {
            kioskStatusText.textContent = 'Screen Wake Lock was declined by the browser. Tap Keep Screen Awake or disable battery saver.';
          }
          paintKioskStatus();
          return false;
        }
      }

      keepAwakeActive = false;
      if (kioskStatusText) {
        kioskStatusText.textContent = 'Screen Wake Lock is not supported in this browser. Install the native Capacitor shell for reliable kiosk wake lock.';
      }
      paintKioskStatus();
      return false;
    }

    async function releaseWakeLock() {
      if (isNative && cap?.plugins?.KeepAwake?.allowSleep) {
        await cap.plugins.KeepAwake.allowSleep().catch(() => {});
      }
      if (wakeLockSentinel && !wakeLockSentinel.released) {
        await wakeLockSentinel.release().catch(() => {});
      }
      wakeLockSentinel = null;
      keepAwakeActive = false;
      paintKioskStatus();
    }

    async function hideSystemBarsIfNative() {
      if (isNative && cap?.plugins?.StatusBar?.hide) {
        try {
          await cap.plugins.StatusBar.hide();
        } catch {
          // Ignore status bar errors on platforms where hiding is restricted.
        }
      }
    }

    async function toggleFullscreen() {
      if (isNative && cap?.plugins?.StatusBar?.hide) {
        await hideSystemBarsIfNative();
        paintKioskStatus();
        return;
      }
      try {
        if (document.fullscreenElement) {
          await document.exitFullscreen();
        } else if (document.documentElement.requestFullscreen) {
          await document.documentElement.requestFullscreen();
        } else if (kioskStatusText) {
          kioskStatusText.textContent = 'Fullscreen API is unavailable here. Use Add to Home Screen for fullscreen launch.';
        }
      } catch {
        if (kioskStatusText) {
          kioskStatusText.textContent = 'Fullscreen request was declined by the browser.';
        }
      }
      paintKioskStatus();
    }

    function stopQrScanner() {
      if (qrRafId !== null) {
        cancelAnimationFrame(qrRafId);
        qrRafId = null;
      }
      if (qrStream) {
        qrStream.getTracks().forEach((track) => track.stop());
        qrStream = null;
      }
      if (qrVideo) {
        qrVideo.srcObject = null;
      }
      if (qrPanel) {
        qrPanel.hidden = true;
      }
    }

    async function startQrScanner() {
      setMessage(qrFallback, '');
      setMessage(formError, '');
      setMessage(formSuccess, '');

      if (typeof window.BarcodeDetector !== 'function' || !navigator.mediaDevices?.getUserMedia) {
        setMessage(
          qrFallback,
          'QR scanning via BarcodeDetector is not supported in this browser or WebView. Enter your PC host and port manually below.'
        );
        return;
      }

      let detector;
      try {
        detector = new window.BarcodeDetector({ formats: ['qr_code'] });
      } catch {
        setMessage(
          qrFallback,
          'QR code format is unavailable in this browser. Enter your PC host and port manually below.'
        );
        return;
      }

      try {
        qrStream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: 'environment' },
          audio: false,
        });
      } catch {
        setMessage(
          qrFallback,
          'Camera access was denied or unavailable. Enter your PC host and port manually below.'
        );
        return;
      }

      qrVideo.srcObject = qrStream;
      qrPanel.hidden = false;
      if (qrStatus) qrStatus.textContent = 'Scanning for an HTTPS AetherDeck origin QR code...';
      await qrVideo.play().catch(() => {});

      const scanFrame = async () => {
        if (!qrStream) return;
        try {
          const codes = await detector.detect(qrVideo);
          if (codes && codes.length > 0 && codes[0].rawValue) {
            const raw = String(codes[0].rawValue).trim();
            const result = validatePcOrigin(raw, {
              defaultPort: Number(portInput.value) || DEFAULT_PORT,
              allowNonPrivate: Boolean(nonPrivateCheckbox?.checked),
            });
            stopQrScanner();
            if (result.ok) {
              hostInput.value = result.origin;
              portInput.value = String(result.port);
              saveOrigin(result.origin);
              renderOriginState(result.origin);
              setMessage(formSuccess, `Saved PC origin from QR code: ${result.origin}`);
            } else {
              hostInput.value = raw;
              setMessage(formError, result.error);
            }
            return;
          }
        } catch {
          // Keep scanning next frame.
        }
        qrRafId = requestAnimationFrame(scanFrame);
      };

      qrRafId = requestAnimationFrame(scanFrame);
    }

    function wireNotificationTapListener() {
      const localNotifs = cap?.plugins?.LocalNotifications;
      if (localNotifs && typeof localNotifs.addListener === 'function') {
        try {
          localNotifs.addListener('localNotificationActionPerformed', (event) => {
            const targetUrl = event?.notification?.extra?.targetUrl;
            if (typeof targetUrl === 'string' && targetUrl) {
              navigateTo(targetUrl);
            }
          });
        } catch {
          // Ignore listener registration errors in unsupported shells.
        }
      }
    }

    async function requestNotificationPermission() {
      const localNotifs = cap?.plugins?.LocalNotifications;
      if (localNotifs && typeof localNotifs.requestPermissions === 'function') {
        try {
          const res = await localNotifs.requestPermissions();
          const granted = res?.display === 'granted';
          if (notifStatusText) {
            notifStatusText.textContent = granted
              ? 'Native local approval notifications are enabled.'
              : 'Notification permission was denied. Enable notifications in tablet Settings.';
          }
          return granted;
        } catch {
          if (notifStatusText) {
            notifStatusText.textContent = 'Could not request native notification permissions.';
          }
          return false;
        }
      }

      if (typeof Notification !== 'undefined' && typeof Notification.requestPermission === 'function') {
        try {
          const permission = await Notification.requestPermission();
          const granted = permission === 'granted';
          if (notifStatusText) {
            notifStatusText.textContent = granted
              ? 'Browser approval notifications are enabled.'
              : 'Browser notification permission is not granted.';
          }
          return granted;
        } catch {
          if (notifStatusText) {
            notifStatusText.textContent = 'Could not request browser notification permission.';
          }
          return false;
        }
      }

      if (notifStatusText) {
        notifStatusText.textContent = 'Local notifications are unavailable in this browser. Use the Capacitor native shell on tablets.';
      }
      return false;
    }

    connectForm.addEventListener('submit', (event) => {
      event.preventDefault();
      setMessage(formError, '');
      setMessage(formSuccess, '');

      const rawHost = hostInput.value.trim();
      const rawPort = portInput.value.trim() ? Number(portInput.value.trim()) : DEFAULT_PORT;
      const result = validatePcOrigin(rawHost, {
        defaultPort: rawPort,
        allowNonPrivate: Boolean(nonPrivateCheckbox?.checked),
      });

      if (!result.ok) {
        setMessage(formError, result.error);
        return;
      }

      saveOrigin(result.origin);
      renderOriginState(result.origin);
      setMessage(formSuccess, `Saved PC origin: ${result.origin}`);
    });

    hostInput.addEventListener('input', updateLiveCertPreview);

    forgetBtn.addEventListener('click', () => {
      clearSavedOrigin();
      renderOriginState('');
      setMessage(formError, '');
      setMessage(formSuccess, 'Cleared saved PC origin from this tablet.');
      updateLiveCertPreview();
    });

    qrScanBtn.addEventListener('click', () => {
      if (qrStream) {
        stopQrScanner();
      } else {
        startQrScanner();
      }
    });

    qrStopBtn.addEventListener('click', stopQrScanner);

    toggleWakeLockBtn.addEventListener('click', () => {
      if (keepAwakeActive) {
        releaseWakeLock();
      } else {
        enableWakeLock();
      }
    });

    toggleKioskBtn.addEventListener('click', toggleFullscreen);

    enableNotifBtn.addEventListener('click', requestNotificationPermission);

    testNotifBtn.addEventListener('click', async () => {
      if (!currentOrigin) {
        setMessage(formError, 'Save a valid HTTPS PC origin before sending a test alert.');
        return;
      }
      const res = await notifyPendingApprovals(1, currentOrigin, { allowNonPrivate: true });
      if (notifStatusText) {
        notifStatusText.textContent = res.sent
          ? `Sent test notification via ${res.channel} linking to ${res.targetUrl}.`
          : 'Enable notification permission first to send a local test alert.';
      }
    });

    document.addEventListener('fullscreenchange', paintKioskStatus);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') {
        enableWakeLock();
        hideSystemBarsIfNative();
      }
    });
    window.addEventListener('pagehide', stopQrScanner);

    const saved = readSavedOrigin();
    if (saved) {
      try {
        const parsed = new URL(saved);
        hostInput.value = parsed.origin;
        portInput.value = parsed.port || '443';
      } catch {
        // Ignore malformed persisted value.
      }
      renderOriginState(saved);
    } else {
      renderOriginState('');
    }

    wireNotificationTapListener();
    hideSystemBarsIfNative();
    enableWakeLock();
    paintKioskStatus();
  }

  return {
    STORAGE_KEY,
    DEFAULT_PORT,
    CERT_SETUP_PORT,
    ALLOWED_ROUTES,
    isValidIpv4,
    isValidHostname,
    isPrivateHost,
    validatePcOrigin,
    buildDeepLink,
    buildSetupCertUrl,
    notifyPendingApprovals,
    initCompanionApp,
  };
});
