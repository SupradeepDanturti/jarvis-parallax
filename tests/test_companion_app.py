"""Validation tests for the Phase 3 AetherDeck companion app (Capacitor 6 + PWA)."""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPANION = ROOT / "companion"
SRC = COMPANION / "src"


class _HtmlSecurityParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inline_event_attrs: list[tuple[str, str]] = []
        self.inline_style_attrs: list[str] = []
        self.style_tags: int = 0
        self.inline_scripts: list[str] = []
        self.external_urls: list[str] = []
        self.csp_values: list[str] = []
        self._in_script = False
        self._script_has_src = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        for name, value in attr_map.items():
            if name.startswith("on"):
                self.inline_event_attrs.append((tag, name))
            if name == "style":
                self.inline_style_attrs.append(tag)
            if name in {"src", "href", "action", "formaction"} and re.match(
                r"^(https?:)?//", value.strip(), re.IGNORECASE
            ):
                self.external_urls.append(f"{tag}[{name}]={value}")
        if tag.lower() == "style":
            self.style_tags += 1
        if tag.lower() == "meta" and attr_map.get("http-equiv", "").lower() == "content-security-policy":
            self.csp_values.append(attr_map.get("content", ""))
        if tag.lower() == "script":
            self._in_script = True
            self._script_has_src = "src" in attr_map
            self._script_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            body = "".join(self._script_buf).strip()
            if body or not self._script_has_src:
                self.inline_scripts.append(body)
            self._in_script = False
            self._script_has_src = False
            self._script_buf = []


def test_package_json_structure() -> None:
    data = json.loads((COMPANION / "package.json").read_text(encoding="utf-8"))
    assert data["name"] == "aetherdeck-companion"
    assert data["version"] == "0.1.0"
    assert data["private"] is True

    deps = data["dependencies"]
    for pkg in (
        "@capacitor/core",
        "@capacitor/status-bar",
        "@capacitor/local-notifications",
        "@capacitor-community/keep-awake",
    ):
        assert pkg in deps, f"Missing dependency {pkg}"
        assert deps[pkg].startswith("^6."), f"{pkg} must use Capacitor 6 range, got {deps[pkg]}"

    dev_deps = data["devDependencies"]
    for pkg in ("@capacitor/cli", "@capacitor/android", "@capacitor/ios"):
        assert pkg in dev_deps, f"Missing devDependency {pkg}"
        assert dev_deps[pkg].startswith("^6."), f"{pkg} must use Capacitor 6 range, got {dev_deps[pkg]}"

    scripts = data["scripts"]
    for name in ("cap:sync", "android:add", "android:open", "ios:add", "ios:open", "check"):
        assert name in scripts, f"Missing script {name}"
    assert scripts["check"] == "node --check src/app.js"


def test_capacitor_config_structure() -> None:
    cfg = json.loads((COMPANION / "capacitor.config.json").read_text(encoding="utf-8"))
    assert cfg["appId"] == "dev.supradeep.aetherdeck"
    assert cfg["appName"] == "AetherDeck"
    assert cfg["webDir"] == "src"
    assert cfg["server"] == {"androidScheme": "https", "cleartext": False}
    assert cfg["plugins"]["StatusBar"] == {"overlaysWebView": True, "style": "DARK"}
    assert cfg["plugins"]["LocalNotifications"] == {
        "smallIcon": "ic_stat_aetherdeck",
        "iconColor": "#bbf780",
    }


def test_manifest_and_icon_structure() -> None:
    manifest = json.loads((SRC / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "AetherDeck"
    assert manifest["short_name"] == "AetherDeck"
    assert manifest["display"] == "fullscreen"
    assert manifest["orientation"] == "landscape"
    assert manifest["background_color"] == "#080b11"
    assert manifest["theme_color"] == "#080b11"
    assert manifest["start_url"] == "./index.html"
    assert manifest["icons"]
    icon_src = manifest["icons"][0]["src"]
    assert "icon.svg" in icon_src
    assert not re.match(r"^(https?:)?//", icon_src, re.IGNORECASE)

    svg = (SRC / "icon.svg").read_text(encoding="utf-8")
    assert "<svg" in svg
    assert "#bbf780" in svg
    assert "#67e8f9" in svg
    assert not re.search(r"https?://(?!www\.w3\.org/2000/svg)", svg)


def test_index_html_csp_no_cdn_no_inline_handlers() -> None:
    html = (SRC / "index.html").read_text(encoding="utf-8")
    parser = _HtmlSecurityParser()
    parser.feed(html)

    expected_csp = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self' https:; base-uri 'none'"
    )
    assert parser.csp_values == [expected_csp]
    assert parser.external_urls == []
    assert parser.inline_event_attrs == []
    assert parser.inline_style_attrs == []
    assert parser.style_tags == 0
    assert parser.inline_scripts == []

    css = (SRC / "styles.css").read_text(encoding="utf-8")
    assert "http://" not in css
    assert "https://" not in css
    assert "@import" not in css


def test_app_js_no_secrets_in_local_storage() -> None:
    source = (SRC / "app.js").read_text(encoding="utf-8")
    assert "aetherdeck_pc_origin" in source
    assert "localStorage.setItem(STORAGE_KEY, origin)" in source
    for forbidden in ("token", "cookie", "pairingcode"):
        for match in re.finditer(r"localStorage[^\n;]{0,120}", source, re.IGNORECASE):
            assert forbidden not in match.group(0).lower(), (
                f"Forbidden term {forbidden!r} found near localStorage: {match.group(0)}"
            )


def test_app_js_syntax_check() -> None:
    result = subprocess.run(
        ["node", "--check", str(SRC / "app.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_app_js_origin_validation_and_bridges() -> None:
    app_js = str(SRC / "app.js")
    script = r"""
const assert = require('node:assert/strict');
const app = require(process.argv[1]);

// Valid private LAN HTTPS origins and bare hosts
for (const [input, expectedOrigin, expectedHost, expectedPort] of [
  ['https://192.168.1.42:18761', 'https://192.168.1.42:18761', '192.168.1.42', 18761],
  ['https://192.168.1.42:18761/', 'https://192.168.1.42:18761', '192.168.1.42', 18761],
  ['https://10.0.0.5:18761', 'https://10.0.0.5:18761', '10.0.0.5', 18761],
  ['https://172.16.4.9:18761', 'https://172.16.4.9:18761', '172.16.4.9', 18761],
  ['https://my-pc.local:18761', 'https://my-pc.local:18761', 'my-pc.local', 18761],
  ['https://localhost:18761', 'https://localhost:18761', 'localhost', 18761],
  ['https://127.0.0.1:18761', 'https://127.0.0.1:18761', '127.0.0.1', 18761],
  ['https://[::1]:18761', 'https://[::1]:18761', '::1', 18761],
  ['192.168.1.42', 'https://192.168.1.42:18761', '192.168.1.42', 18761],
  ['my-pc.local', 'https://my-pc.local:18761', 'my-pc.local', 18761],
  ['localhost', 'https://localhost:18761', 'localhost', 18761],
  ['https://192.168.1.42', 'https://192.168.1.42', '192.168.1.42', 443],
]) {
  const res = app.validatePcOrigin(input);
  assert.equal(res.ok, true, `Expected valid for ${input}, got ${JSON.stringify(res)}`);
  assert.equal(res.origin, expectedOrigin);
  assert.equal(res.host, expectedHost);
  assert.equal(res.port, expectedPort);
  assert.equal(res.isPrivate, true);
}

// Rejected non-HTTPS schemes, embedded credentials, paths, queries, fragments, malformed hosts
for (const bad of [
  '',
  '   ',
  'http://192.168.1.42:18761',
  'ftp://192.168.1.42:18761',
  'file:///etc/passwd',
  'javascript:alert(1)',
  'http:192.168.1.42',
  'https://user:pass@192.168.1.42:18761',
  'https://user@192.168.1.42:18761',
  'https://@192.168.1.42:18761',
  'user:pass@192.168.1.42',
  'https://192.168.1.42:18761/admin',
  'https://192.168.1.42:18761/?a=1',
  'https://192.168.1.42:18761/#home',
  'https://192.168.1.42:18761?',
  'https://192.168.1.42:18761#',
  '192.168.1.42/foo',
  'https://',
  'not a host',
  'https://999.1.1.1:18761',
  'https://192.168.01.1:18761',
  'https://192.168.1.42:99999',
  'https://192.168.1.42:abc',
  'https://192.168.1.42\\@evil.example',
]) {
  const res = app.validatePcOrigin(bad);
  assert.equal(res.ok, false, `Expected rejection for ${bad}, got ${JSON.stringify(res)}`);
}

// Non-private hosts rejected without explicit confirmation, accepted with override
for (const nonPrivate of [
  'https://example.com:18761',
  'https://8.8.8.8:18761',
  'https://172.32.0.1:18761',
]) {
  const denied = app.validatePcOrigin(nonPrivate);
  assert.equal(denied.ok, false);
  assert.equal(denied.requiresNonPrivateConfirmation, true);

  const allowed = app.validatePcOrigin(nonPrivate, { allowNonPrivate: true });
  assert.equal(allowed.ok, true);
  assert.equal(allowed.isPrivate, false);
}

// Deep links and CA setup URL
assert.equal(app.buildDeepLink('https://192.168.1.42:18761', 'home'), 'https://192.168.1.42:18761/#home');
assert.equal(app.buildDeepLink('https://192.168.1.42:18761', 'approvals'), 'https://192.168.1.42:18761/#approvals');
assert.equal(app.buildDeepLink('https://192.168.1.42:18761', 'setup'), 'https://192.168.1.42:18761/#setup');
assert.equal(app.buildDeepLink('https://192.168.1.42:18761', 'unknown'), null);
assert.equal(app.buildDeepLink('http://192.168.1.42:18761', 'home'), null);
assert.equal(app.buildSetupCertUrl('192.168.1.42'), 'http://192.168.1.42:18760');
assert.equal(app.buildSetupCertUrl('https://192.168.1.42:18761'), 'http://192.168.1.42:18760');
assert.equal(app.buildSetupCertUrl('https://[::1]:18761'), 'http://[::1]:18760');
assert.equal(app.buildSetupCertUrl('http://192.168.1.42:18761'), null);

// Notification bridge (Capacitor + Web Notification fallback)
(async () => {
  const scheduled = [];
  const capRes = await app.notifyPendingApprovals(3, 'https://192.168.1.42:18761', {
    capacitor: {
      isNative: true,
      plugins: {
        LocalNotifications: {
          async checkPermissions() { return { display: 'granted' }; },
          async schedule(payload) { scheduled.push(payload); },
        },
      },
    },
  });
  assert.equal(capRes.sent, true);
  assert.equal(capRes.channel, 'capacitor');
  assert.equal(capRes.targetUrl, 'https://192.168.1.42:18761/#approvals');
  assert.equal(scheduled[0].notifications[0].extra.targetUrl, 'https://192.168.1.42:18761/#approvals');

  let clickedTarget = null;
  function FakeNotification(title, opts) {
    this.title = title;
    this.opts = opts;
    setImmediate(() => {
      if (typeof this.onclick === 'function') this.onclick();
    });
  }
  FakeNotification.permission = 'granted';
  const webRes = await app.notifyPendingApprovals(1, 'https://192.168.1.42:18761', {
    capacitor: null,
    Notification: FakeNotification,
    onNavigate: (url) => { clickedTarget = url; },
  });
  assert.equal(webRes.sent, true);
  assert.equal(webRes.channel, 'web');
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(clickedTarget, 'https://192.168.1.42:18761/#approvals');

  const badCount = await app.notifyPendingApprovals(0, 'https://192.168.1.42:18761');
  assert.equal(badCount.sent, false);
  const badOrigin = await app.notifyPendingApprovals(2, 'http://192.168.1.42:18761');
  assert.equal(badOrigin.sent, false);
  console.log('COMPANION_NODE_TESTS_OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    result = subprocess.run(
        ["node", "-e", script, app_js],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    assert "COMPANION_NODE_TESTS_OK" in result.stdout
