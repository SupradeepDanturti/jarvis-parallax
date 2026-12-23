'use strict';

/**
 * Paste your live Lemon Squeezy or Polar.sh checkout URLs and GitHub Release
 * download link here before deploying docs/launch-site/ to Cloudflare Pages.
 * Leave any URL blank to automatically open the built-in Checkout / Early Access modal.
 */
const CHECKOUT_CONFIG = {
  provider: 'lemonsqueezy', // 'lemonsqueezy' | 'polar'
  freeDownloadUrl: '',      // e.g. 'https://github.com/SupradeepDanturti/jarvis-parallax/releases/latest'
  proCheckoutUrl: '',       // e.g. 'https://store.supradeep.dev/checkout/buy/YOUR_PRO_VARIANT'
  cloudCheckoutUrl: '',     // e.g. 'https://store.supradeep.dev/checkout/buy/YOUR_CLOUD_VARIANT'
  waitlistEndpoint: '',     // Optional POST JSON endpoint (e.g. Cloudflare Worker / Formspree)
  supportEmail: 'hello@supradeep.dev',
};

const SCREENS = {
  home: {
    badge: 'Home HUD',
    title: 'The desk display & floating dock',
    description:
      'Greeted with “At your service” over NASA’s local Black Hole animation, with a single horizontal vitals strip, media transport, and one-tap app launchers.',
    src: '../screenshots/home.jpg',
    alt: 'Jarvis Parallax Home screen with black-hole artwork, live telemetry strip, and floating dock',
    highlights: [
      'Real-time CPU, RAM & GPU glance',
      'Continuous hold-to-adjust PC volume',
      'Auto screen wake-lock on approved tablets',
    ],
  },
  gaming: {
    badge: 'Live Telemetry',
    title: 'Real-time CPU, RAM, GPU & network vitals',
    description:
      'Watch live per-core utilization, NVIDIA GPU temperatures, VRAM load, and adapter throughput streamed straight from your PC with zero cloud delay.',
    src: '../screenshots/gaming.jpg',
    alt: 'Jarvis Parallax Live Telemetry screen showing CPU, RAM, GPU, and system readings',
    highlights: [
      'Native psutil + NVIDIA GPU telemetry',
      '1-hour in-memory rolling history graphs',
      'Automatic thermal & high-load voice alerts',
    ],
  },
  games: {
    badge: 'Game Library',
    title: 'Auto-detected Steam, Epic, GOG & Riot library',
    description:
      'Swipe through a sideways poster gallery of every installed PC game with locally cached artwork, launcher filters, and 44px touch Play buttons.',
    src: '../screenshots/games.jpg',
    alt: 'Jarvis Parallax Game Library showing installed PC games with cover art and Play buttons',
    highlights: [
      'Zero launcher login or cloud scraping',
      'Auto-switches display when a game launches',
      'Supports custom portable games via local config',
    ],
  },
  clock: {
    badge: 'Split-Flap Clock',
    title: 'Full-screen mechanical flip clock & focus timer',
    description:
      'Classic split-flap digits in 12-hour or 24-hour mode with immersive fullscreen, shared PC focus countdowns, and optional Minimal, Analog, and Moon faces.',
    src: '../screenshots/clock.jpg',
    alt: 'Jarvis Parallax full-screen split-flap clock with floating dock',
    highlights: [
      'True split-flap transitions (respects reduced motion)',
      'Shared PC Focus timer synced across displays',
      'One-tap Immersive view hides the dock',
    ],
  },
  ambient: {
    badge: 'Ambient',
    title: 'Local 60fps Event Horizon, Neon Drift & Aurora scenes',
    description:
      'Four local animated loops — including NASA’s edge-on Black Hole — play silently with zero internet streaming and auto-pause when hidden.',
    src: '../screenshots/ambient.jpg',
    alt: 'Jarvis Parallax Ambient screen displaying Event Horizon artwork and scene switcher',
    highlights: [
      '100% local video loops — zero streaming bandwidth',
      'Per-screen or unified background preferences',
      'Automatic pause on hidden tab or unpairing',
    ],
  },
  media: {
    badge: 'Now Playing',
    title: 'Windows media session art, seek bar & tactile volume',
    description:
      'Mirrors Windows’ active Spotify or Brave media session with album artwork, synced play/pause state, progress seeking, and hold-to-repeat volume buttons.',
    src: '../screenshots/media.jpg',
    alt: 'Jarvis Parallax Now Playing screen with album artwork and playback controls',
    highlights: [
      'Follows real Windows SMTC playback state',
      'Artwork & metadata stay strictly local',
      'Hold volume up/down for smooth continuous ramps',
    ],
  },
  voice: {
    badge: 'Jarvis Voice',
    title: 'Local wake-word + Piper neural voice + spoken alerts',
    description:
      'Say “Jarvis, show the games screen” or “How much RAM am I using?” Wake detection and Piper speech run locally on CPU and pause whenever Windows is locked.',
    src: '../screenshots/voice.jpg',
    alt: 'Jarvis Voice settings screen with microphone and speaker selectors',
    highlights: [
      'Local ONNX wake-word & Piper neural voice',
      '15s / 30s hands-free follow-up listening',
      'Spoken CPU/RAM/GPU thermal warnings with cooldown',
    ],
  },
  rest: {
    badge: 'Rest Mode',
    title: 'One-tap monitor sleep, dim night clock & Jarvis alarm',
    description:
      'Say “Jarvis, enter rest mode” to power off DDC/CI desk monitors while keeping your PC awake and leaving a dim clock. Wake up to a spoken local Jarvis alarm.',
    src: '../screenshots/rest.jpg',
    alt: 'Jarvis Parallax Rest mode and alarm screen with monitor sleep and wake alarm controls',
    highlights: [
      'Powers off supported DDC/CI desk monitors',
      'Offline Piper alarm works even when Windows is locked',
      'Five-minute snooze & automatic monitor wake',
    ],
  },
};

const TIER_MODAL_COPY = {
  free: {
    badge: 'Jarvis Parallax Free — $0',
    title: 'Download Jarvis Parallax Free',
    description:
      'Get the signed Windows installer link as soon as the public release drops, or build directly from our open-source repository right now.',
    submitLabel: 'Send Me the Free Installer Link',
    perks: [
      'Per-user Windows installer (no UAC admin prompt)',
      '60-second QR tablet pairing over local HTTPS',
      'Live telemetry, game launcher, split-flap clock & ambient loops',
    ],
  },
  pro: {
    badge: 'Jarvis Parallax Pro — $29 One-Time',
    title: 'Reserve Jarvis Parallax Pro ($29)',
    description:
      'Direct checkout opens shortly via ' +
      (CHECKOUT_CONFIG.provider === 'polar' ? 'Polar.sh' : 'Lemon Squeezy') +
      '. Drop your email to receive your launch link & offline Ed25519 Pro license key.',
    submitLabel: 'Get Instant Checkout Link ($29)',
    perks: [
      'One-time $29 payment — lifetime v1.x updates & offline Ed25519 key',
      'Jarvis local voice, DDC/CI Rest Mode, unlimited tablets & HWiNFO',
      '30-day no-questions-asked refund guarantee',
    ],
  },
  cloud: {
    badge: 'Harness Cloud Pro — $19/mo',
    title: 'Join Harness Cloud Pro ($19/mo)',
    description:
      'Always-on 24/7 autonomous Personal Agent Harness with 1-click OAuth connectors and mobile push approvals. Reserve your spot in the next onboarding cohort.',
    submitLabel: 'Request Harness Cloud Access',
    perks: [
      'Includes full Jarvis Parallax Pro desktop license',
      '24/7 cloud agent + Google Calendar, Gmail, Sheets & GitHub OAuth',
      'Digest-locked mobile push approvals & encrypted sync',
    ],
  },
};

function initScreenGallery() {
  const tabs = Array.from(document.querySelectorAll('.gallery-tab'));
  const img = document.getElementById('gallery-image');
  const badge = document.getElementById('gallery-badge');
  const title = document.getElementById('gallery-title');
  const description = document.getElementById('gallery-description');
  const highlights = document.getElementById('gallery-highlights');

  if (!tabs.length || !img) {
    return;
  }

  let swapTimer = null;

  function selectScreen(key) {
    const screen = SCREENS[key];
    if (!screen) {
      return;
    }

    tabs.forEach((tab) => {
      const active = tab.dataset.screen === key;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    if (swapTimer) {
      window.clearTimeout(swapTimer);
    }

    img.classList.add('is-swapping');
    swapTimer = window.setTimeout(() => {
      img.src = screen.src;
      img.alt = screen.alt;
      if (badge) badge.textContent = screen.badge;
      if (title) title.textContent = screen.title;
      if (description) description.textContent = screen.description;
      if (highlights) {
        highlights.innerHTML = '';
        screen.highlights.forEach((item) => {
          const li = document.createElement('li');
          li.textContent = item;
          highlights.appendChild(li);
        });
      }
      img.classList.remove('is-swapping');
    }, 110);
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => selectScreen(tab.dataset.screen));
    tab.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        event.preventDefault();
        const delta = event.key === 'ArrowRight' ? 1 : -1;
        const next = tabs[(index + delta + tabs.length) % tabs.length];
        next.focus();
        selectScreen(next.dataset.screen);
      }
    });
  });
}

function initFaqAccordion() {
  const triggers = Array.from(document.querySelectorAll('.faq-trigger'));
  triggers.forEach((trigger) => {
    trigger.addEventListener('click', () => {
      const expanded = trigger.getAttribute('aria-expanded') === 'true';
      const panel = trigger.nextElementSibling;
      trigger.setAttribute('aria-expanded', expanded ? 'false' : 'true');
      if (panel) {
        panel.hidden = expanded;
      }
    });
  });
}

function resolveCheckoutUrl(tier) {
  if (tier === 'free') return CHECKOUT_CONFIG.freeDownloadUrl.trim();
  if (tier === 'pro') return CHECKOUT_CONFIG.proCheckoutUrl.trim();
  if (tier === 'cloud') return CHECKOUT_CONFIG.cloudCheckoutUrl.trim();
  return '';
}

function initCheckoutModal() {
  const modal = document.getElementById('checkout-modal');
  const closeBtn = document.getElementById('modal-close-btn');
  const badgeEl = document.getElementById('modal-badge');
  const titleEl = document.getElementById('modal-title');
  const descEl = document.getElementById('modal-description');
  const perksEl = document.getElementById('modal-perks');
  const form = document.getElementById('waitlist-form');
  const emailInput = document.getElementById('waitlist-email');
  const submitBtn = document.getElementById('waitlist-submit');
  const statusEl = document.getElementById('modal-status');

  if (!modal) {
    return;
  }

  let activeTier = 'pro';

  function openModal(tier) {
    activeTier = TIER_MODAL_COPY[tier] ? tier : 'pro';
    const copy = TIER_MODAL_COPY[activeTier];
    if (badgeEl) badgeEl.textContent = copy.badge;
    if (titleEl) titleEl.textContent = copy.title;
    if (descEl) descEl.textContent = copy.description;
    if (submitBtn) submitBtn.textContent = copy.submitLabel;
    if (statusEl) statusEl.textContent = '';
    if (perksEl) {
      perksEl.innerHTML = '';
      copy.perks.forEach((perk) => {
        const li = document.createElement('li');
        li.textContent = perk;
        perksEl.appendChild(li);
      });
    }
    modal.hidden = false;
    if (emailInput) {
      emailInput.value = '';
      emailInput.focus();
    }
  }

  function closeModal() {
    modal.hidden = true;
  }

  document.querySelectorAll('[data-checkout]').forEach((button) => {
    button.addEventListener('click', () => {
      const tier = button.getAttribute('data-checkout') || 'pro';
      const url = resolveCheckoutUrl(tier);
      if (url) {
        window.open(url, '_blank', 'noopener,noreferrer');
      } else {
        openModal(tier);
      }
    });
  });

  if (closeBtn) {
    closeBtn.addEventListener('click', closeModal);
  }

  modal.addEventListener('click', (event) => {
    if (event.target === modal) {
      closeModal();
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !modal.hidden) {
      closeModal();
    }
  });

  if (form) {
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const email = emailInput ? emailInput.value.trim() : '';
      if (!email) {
        return;
      }

      const endpoint = CHECKOUT_CONFIG.waitlistEndpoint.trim();
      if (endpoint) {
        try {
          const response = await fetch(endpoint, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email, tier: activeTier, product: 'jarvis-parallax' }),
          });
          if (!response.ok) {
            throw new Error('Waitlist request failed');
          }
          if (statusEl) {
            statusEl.textContent = 'You are on the priority list! Check your inbox shortly.';
          }
          form.reset();
          return;
        } catch (_err) {
          // Fall back gracefully to mailto confirmation below.
        }
      }

      const subject = encodeURIComponent(`Jarvis Parallax (${activeTier.toUpperCase()}) Early Access`);
      const body = encodeURIComponent(`Hi Supradeep,\n\nPlease send me the link for Jarvis Parallax (${activeTier}).\nEmail: ${email}\n`);
      if (statusEl) {
        statusEl.textContent = `Saved locally for ${email}. You can also email ${CHECKOUT_CONFIG.supportEmail} directly.`;
      }
      const mailto = `mailto:${CHECKOUT_CONFIG.supportEmail}?subject=${subject}&body=${body}`;
      const existingLink = modal.querySelector('.mailto-fallback');
      if (existingLink) {
        existingLink.setAttribute('href', mailto);
      } else if (statusEl) {
        const link = document.createElement('a');
        link.className = 'mailto-fallback';
        link.href = mailto;
        link.textContent = ' Open email draft →';
        link.style.color = '#38e8ff';
        statusEl.appendChild(link);
      }
      form.reset();
    });
  }
}

if (typeof document !== 'undefined') {
  document.addEventListener('DOMContentLoaded', () => {
    initScreenGallery();
    initFaqAccordion();
    initCheckoutModal();
  });
}
