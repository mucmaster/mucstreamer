// "Prepare an SD card" (prepare.html): builds the two cloud-init files Raspberry Pi OS 13 reads from the SD card's
// boot partition at first boot. Everything happens in this browser; nothing is sent anywhere.
// The layout copies what Raspberry Pi Imager 2 writes (checked against a real card, Dec 2026), plus a first-boot
// command that fetches and runs https://mucbits.ca/mucstreamer/install.sh, and a reboot when it has worked. If it fails, the Pi
// stays up with its red light flashing fast.
"use strict";

const INSTALL_URL = "https://mucbits.ca/mucstreamer/install.sh";

// YAML double-quoted scalars are JSON strings, so JSON.stringify quotes anything safely.
const q = (s) => JSON.stringify(String(s));

function problems(v) {
  const out = [];
  if (!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(v.name)) out.push("Name: lower-case letters, digits and -, up to 63");
  if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(v.user)) out.push("User: lower-case letters, digits, _ and -");
  if (v.ssid) {
    if (v.ssid.length > 32) out.push("Wi-Fi network: up to 32 characters");
    if (v.password && (v.password.length < 8 || v.password.length > 63)) out.push("Wi-Fi password: 8 to 63 characters");
    if (!/^[A-Z]{2}$/.test(v.country)) out.push("Country: two letters, e.g. CA");
  }
  if (v.key && !/^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)|sk-\S+) [A-Za-z0-9+/=]+( .*)?$/.test(v.key)) out.push("SSH key: one public key line (ssh-ed25519 AAAA…)");
  return out;
}

function userData(v) {
  const lines = [
    "#cloud-config",
    "# Made by mucbits.ca/mucstreamer/prepare.html: MUCstreamer installs itself at first boot, then the Pi restarts once.",
    "manage_resolv_conf: false",
    "",
    `hostname: ${q(v.name)}`,
    "manage_etc_hosts: true",
    "packages:",
    "- avahi-daemon",
    "apt:",
    "  preserve_sources_list: true",
    "  conf: |",
    "    Acquire {",
    "      Check-Date \"false\";",
    "    };",
  ];
  if (v.timezone) lines.push(`timezone: ${q(v.timezone)}`);
  lines.push(
    "user:",
    `  name: ${q(v.user)}`,
    "  shell: /bin/bash",
    "  lock_passwd: true",
    "  sudo: \"ALL=(ALL) NOPASSWD:ALL\"",
  );
  if (v.key) lines.push("  ssh_authorized_keys:", `    - ${q(v.key)}`);
  lines.push("ssh_pwauth: false", "runcmd:");
  if (v.key) lines.push("  - [ systemctl, enable, --now, ssh ]");
  // Led from a browser (no Android app): a flag on the boot partition, kept by a factory reset (mucstream_browsers.py).
  if (v.lead === "browser") lines.push("  - [ touch, /boot/firmware/mucstreamer-browser ]");
  lines.push(
    // The Pi has no clock battery: wait for network time (up to 5 minutes) before HTTPS.
    "  - - sh",
    "    - -c",
    "    - |",
    "      for i in $(seq 60); do [ \"$(timedatectl show -p NTPSynchronized --value)\" = yes ] && break; sleep 5; done",
    `      if curl -fsSL --retry 10 --retry-delay 10 --retry-all-errors -o /run/mucstreamer-install.sh ${INSTALL_URL} &&`,
    "        sh /run/mucstreamer-install.sh --no-reboot; then touch /run/mucstreamer-installed; exit 0; fi",
    // Failed (the script flashes the red light itself; this covers a download that never came): green off, red
    // flashing fast, and no restart, so the light stays until someone looks.
    "      for l in /sys/class/leds/ACT /sys/class/leds/led0; do echo none >$l/trigger; done 2>/dev/null",
    "      for l in /sys/class/leds/PWR /sys/class/leds/led1; do echo timer >$l/trigger; echo 100 >$l/delay_on; echo 100 >$l/delay_off; done 2>/dev/null",
    "      exit 1",
    "power_state:",
    "  mode: reboot",
    "  message: MUCstreamer first install finished",
    "  condition: test -e /run/mucstreamer-installed",
    "",
  );
  return lines.join("\n");
}

function networkConfig(v) {
  const lines = [
    "network:",
    "  version: 2",
    "  ethernets:",
    "    eth0:",
    "      dhcp4: true",
    "      dhcp6: true",
    "      optional: true",
  ];
  if (v.ssid) {
    lines.push(
      "  wifis:",
      "    wlan0:",
      "      dhcp4: true",
      `      regulatory-domain: ${q(v.country)}`,
      "      access-points:",
      `        ${q(v.ssid)}:`,
      v.password ? `          password: ${q(v.password)}` : "          {}",
      "      optional: true",
    );
  }
  return lines.join("\n") + "\n";
}

if (typeof module !== "undefined") module.exports = { problems, userData, networkConfig };

if (typeof document !== "undefined") {
  const $ = (id) => document.getElementById(id);
  const region = (navigator.language || "").split("-")[1];
  if (region && /^[A-Z]{2}$/.test(region)) $("country").value = region;
  $("timezone").value = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  const urls = [];
  $("make").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = {
      name: $("name").value.trim().toLowerCase(), user: $("user").value.trim(),
      ssid: $("ssid").value, password: $("password").value,
      country: $("country").value.trim().toUpperCase(), timezone: $("timezone").value.trim(),
      key: $("key").value.trim(), lead: $("lead").value,
    };
    const bad = problems(v);
    $("problems").textContent = bad.join(". ");
    $("files").hidden = bad.length > 0;
    if (bad.length) return;
    urls.splice(0).forEach(URL.revokeObjectURL);
    for (const [id, text] of [["user-data", userData(v)], ["network-config", networkConfig(v)]]) {
      const url = URL.createObjectURL(new Blob([text], { type: "application/octet-stream" }));
      urls.push(url);
      $(id).href = url;
    }
  });
}
