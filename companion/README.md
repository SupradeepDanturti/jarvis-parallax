# AetherDeck Companion App

Thin, zero-CDN **Capacitor 6 + PWA** kiosk wrapper for **AetherDeck / Jarvis Parallax** on Android tablets and iPadOS.

## What it does

- **Connect / QR Pairing:** Scans an HTTPS origin QR code using the browser&rsquo;s native `BarcodeDetector` (with clean fallback to manual host/port input, defaulting to port `18761`).
- **Strict HTTPS origin validation:** Accepts private LAN IPv4 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`), `.local`, `localhost`, and IPv6 loopback/ULA. Rejects non-HTTPS schemes, embedded credentials, paths, queries, and fragments. Non-private hosts require explicit confirmation.
- **Minimal local storage:** Stores **only** `aetherdeck_pc_origin` in `localStorage`. Never stores cookies, pairing codes, or bearer tokens.
- **Trusted HTTPS guidance:** Shows the setup-only certificate URL (`http://<HOST>:18760`) and reminds you to verify the SHA-256 fingerprint against `G16 Command Center.txt` (or transfer over USB). Never bypass TLS warnings.
- **Kiosk & Wake-Lock Bridge:** Automatically acquires Capacitor `KeepAwake` + `StatusBar.hide()` in native shells and falls back to the Web Screen Wake Lock API + Fullscreen API in browsers.
- **Ambient Approval Notifications:** Exposes `notifyPendingApprovals(count, origin)` using Capacitor `LocalNotifications` (with Web `Notification` fallback) and deep-links to `${origin}/#approvals` on tap.

## Quick checks

```powershell
cd D:\TabletDashboard\companion
npm run check
```

## Android APK build & sideload

Prerequisites: Node.js 18+, Android Studio (with Android SDK & JDK 17).

```powershell
cd D:\TabletDashboard\companion
npm install
npx cap add android
npx cap sync
npx cap open android
```

In Android Studio:

1. Add a white monochrome small notification icon drawable named `ic_stat_aetherdeck` under `android/app/src/main/res/drawable/` (referenced by `capacitor.config.json`).
2. Add `<uses-permission android:name="android.permission.CAMERA" />` in `AndroidManifest.xml` if you want in-app QR scanning.
3. Build a debug APK (**Build → Build Bundle(s) / APK(s) → Build APK(s)**) and sideload it onto your tablet over USB or ADB (`adb install app-debug.apk`).
4. Before launching AetherDeck, install your PC&rsquo;s public **G16 Dashboard CA.cer** in Android **Settings → Security → Install a certificate → CA certificate** and verify its SHA-256 fingerprint.

## iPadOS Xcode build & sideload

Prerequisites: macOS with Xcode 15+, Node.js 18+, CocoaPods.

```bash
cd companion
npm install
npx cap add ios
npx cap sync
npx cap open ios
```

In Xcode:

1. Select your signing team under **Signing & Capabilities**.
2. Add `NSCameraUsageDescription` to `ios/App/App/Info.plist` if you want QR code scanning.
3. Connect your iPad, choose it as the build target, and click **Run** to sideload.
4. Install your PC&rsquo;s public **G16 Dashboard CA.cer** profile in iPadOS **Settings**, then enable full trust under **General → About → Certificate Trust Settings**.

## PWA "Add to Home Screen" (no native build required)

### Android Chrome

1. Install **G16 Dashboard CA.cer** as a CA certificate first and verify its SHA-256 fingerprint.
2. Open the companion app URL over HTTPS in Chrome.
3. Tap **⋮ → Add to Home screen** (or **Install app**).
4. Launch from the home screen icon for fullscreen landscape kiosk mode.

### iPadOS Safari

1. Install and trust **G16 Dashboard CA.cer** first.
2. Open the companion app URL over HTTPS in Safari.
3. Tap **Share → Add to Home Screen**.
4. Open from the home screen icon for standalone landscape display.
