"use strict";
// Home Assistant connection form. Only shown where the app stores its own connection (Umbrel).
(async function () {
  const s = await (await fetch("/api/connection", { cache: "no-store" })).json();
  if (!s.editable) return;
  const input = (id, type, value) => el("input", { id, type, value, autocomplete: "off" });
  const url = input("c-url", "url", s.url);
  const token = input("c-token", "password", "");
  const write = el("input", { id: "c-write", type: "checkbox" });
  write.checked = s.write;
  const msg = el("span", { role: "status", class: "auto-detail" });
  const btn = el("button", { type: "button", text: "Save connection" });
  btn.addEventListener("click", async () => {
    const sess = await (await fetch("/api/session", { cache: "no-store" })).json();
    const r = await fetch("/api/connect", { method: "POST",
      headers: { "Content-Type": "application/json", "X-SP-Token": sess.csrf },
      body: JSON.stringify({ url: url.value, token: token.value, write: write.checked }) });
    const out = await r.json();
    if (!r.ok) { msg.textContent = out.error || "Couldn't save."; return; }
    token.value = ""; msg.textContent = "Saved."; load(true);
  });
  const field = (label, node) => el("div", { class: "field" }, [el("label", { for: node.id, text: label }), node]);
  const panel = el("details", { class: "panel" }, [
    el("summary", { text: "Home Assistant connection" }),
    field("Address", url),
    field(s.has_token ? "Token (leave empty to keep it)" : "Long-lived access token", token),
    field("Allow saving changes to Home Assistant", write),
    el("div", { class: "row-actions" }, [btn, msg]),
  ]);
  panel.open = !s.has_token;
  document.getElementById("connection").replaceChildren(panel);
})();
