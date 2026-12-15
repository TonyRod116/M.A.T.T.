"use strict";
const byId = id => document.getElementById(id);
let ticket = "";
let code = "";
let generation = 0;
let expiryTimer;

function clear() {
  generation++;
  clearTimeout(expiryTimer);
  code = ticket = "";
  byId("code").value = "";
  byId("code").hidden = true;
  byId("reveal").textContent = "Show code";
  byId("reveal").setAttribute("aria-pressed", "false");
  byId("details").hidden = true;
  byId("claim").hidden = false;
  byId("claim").disabled = true;
  byId("status").textContent = "Open Pair M.A.T.T. on your computer for a fresh QR.";
}

function readTicket() {
  const incoming = location.hash.slice(1);
  history.replaceState(null, "", "/pair");
  clear();
  if (/^[A-Za-z0-9_-]{43}$/.test(incoming)) {
    ticket = incoming;
    byId("claim").disabled = false;
    byId("status").textContent = "";
  }
}

byId("claim").onclick = async () => {
  const attempt = generation;
  byId("claim").disabled = true;
  try {
    const response = await fetch("/v1/pair", {method:"POST", credentials:"omit", redirect:"error", cache:"no-store",
      headers:{"Content-Type":"application/json"}, body:JSON.stringify({ticket})});
    if (attempt !== generation) return;
    if (!response.ok) { clear(); return; }
    const result = await response.json();
    if (attempt !== generation) return;
    if (!/^[A-Za-z0-9_-]{43}$/.test(result.token || "")) { clear(); return; }
    code = result.token;
    ticket = "";
    byId("claim").hidden = true;
    byId("address").textContent = location.origin;
    byId("details").hidden = false;
    byId("status").textContent = "Paste both values in M.A.T.T., then tap Check and save.";
    expiryTimer = setTimeout(clear, 300000);
  } catch {
    if (attempt !== generation) return;
    byId("status").textContent = "Check that Tailscale is connected, then scan a fresh QR.";
    byId("claim").disabled = false;
  }
};
async function copy(value, label) {
  try { await navigator.clipboard.writeText(value); byId("status").textContent = label + " copied."; }
  catch { byId("status").textContent = "Open this page in Safari, or press and hold the value to copy it."; }
}
byId("copy-address").onclick = () => copy(location.origin,"Address");
byId("copy-code").onclick = () => { if (code) copy(code,"Pairing code"); };
byId("reveal").onclick = () => {
  const field = byId("code");
  field.hidden = !field.hidden;
  field.value = field.hidden ? "" : code;
  byId("reveal").textContent = field.hidden ? "Show code" : "Hide code";
  byId("reveal").setAttribute("aria-pressed", String(!field.hidden));
  if (!field.hidden) field.select();
};
window.addEventListener("pagehide", clear);
window.addEventListener("hashchange", readTicket);
readTicket();
