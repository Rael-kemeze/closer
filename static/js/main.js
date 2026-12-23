/* CLOSER AI - main.js
   - menu mobile
   - graphique des ventes (SVG, sans librairie)
   - simulateur WhatsApp (appel au moteur GROQ)
   - zone QR Code */
(function () {
  "use strict";

  const fmt = (n) => Math.round(Number(n) || 0).toLocaleString("fr-FR") + " FCFA";
  const ACTIONS = {
    justifier_prix: "Justifier le prix",
    proposer_bonus: "Proposer un bonus",
    proposer_pack_quantite: "Proposer un pack quantité",
    conclure_vente: "Conclure la vente",
    abandonner: "Abandonner",
    relancer_plus_tard: "Relancer plus tard",
  };
  const STATUS_CLASS = {
    "Gagné": "won", "Perdu": "lost", "En négociation": "nego", "À relancer": "follow", "Nouveau": "new",
  };
  const ICON_ALERT = '<svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>';

  // ---------- Menu mobile ----------
  const menuBtn = document.getElementById("menu-btn");
  const sidebar = document.getElementById("sidebar");
  if (menuBtn && sidebar) menuBtn.addEventListener("click", () => sidebar.classList.toggle("open"));

  // ---------- Graphique des ventes ----------
  function drawChart() {
    const box = document.getElementById("sales-chart");
    const dataEl = document.getElementById("chart-data");
    if (!box || !dataEl) return;
    const { labels, values } = JSON.parse(dataEl.textContent);
    const W = 800, H = 240, pad = { l: 56, r: 10, t: 14, b: 28 };
    const max = Math.max(...values, 1);
    const bw = (W - pad.l - pad.r) / values.length;
    let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" width="100%" height="100%">`;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + ((H - pad.t - pad.b) * i) / 4;
      svg += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y}" y2="${y}" stroke="#F1F5F9"/>`;
      svg += `<text x="${pad.l - 8}" y="${y + 4}" text-anchor="end">${Math.round(max * (1 - i / 4)).toLocaleString("fr-FR")}</text>`;
    }
    values.forEach((v, i) => {
      const h = ((H - pad.t - pad.b) * v) / max;
      const x = pad.l + i * bw + bw * 0.18;
      const y = H - pad.b - h;
      svg += `<rect x="${x}" y="${y}" width="${bw * 0.64}" height="${Math.max(h, 0)}" rx="4" fill="#25D366"><title>${labels[i]} : ${fmt(v)}</title></rect>`;
      if (i % 2 === 0) svg += `<text x="${x + bw * 0.32}" y="${H - 8}" text-anchor="middle">${labels[i]}</text>`;
    });
    box.innerHTML = svg + "</svg>";
  }

  // ---------- Simulateur ----------
  function initSimulator() {
    const sim = document.getElementById("sim");
    if (!sim) return;
    const body = document.getElementById("chat-body");
    const typing = document.getElementById("typing");
    const empty = document.getElementById("chat-empty");
    const form = document.getElementById("chat-form");
    const input = document.getElementById("chat-text");
    const sendBtn = document.getElementById("chat-send");
    const products = sim.querySelectorAll(".sim-product");
    let productId = products[0] ? products[0].dataset.id : null;
    let convId = null;
    let busy = false;

    const time = () => new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });

    function addBubble(text, cls, imgSrc) {
      if (empty) empty.style.display = "none";
      const b = document.createElement("div");
      b.className = "bubble " + cls;
      if (imgSrc) {
        const im = document.createElement("img");
        im.className = "bubble-img"; im.src = imgSrc; im.alt = "Image envoyée";
        b.appendChild(im);
      }
      if (text) {
        const t = document.createElement("span");
        t.textContent = text;           // textContent : pas de HTML injecté
        b.appendChild(t);
      }
      const tm = document.createElement("span");
      tm.className = "time";
      tm.textContent = time();
      b.appendChild(tm);
      body.insertBefore(b, typing);
      body.scrollTop = body.scrollHeight;
    }

    function addNote(text) {
      const b = document.createElement("div");
      b.className = "bubble note";
      b.textContent = text;
      body.insertBefore(b, typing);
      body.scrollTop = body.scrollHeight;
    }

    // ----- image jointe (réduite à 1024 px avant l'envoi)
    const attachBtn = document.getElementById("attach-btn");
    const attachFile = document.getElementById("attach-file");
    const attachBox = document.getElementById("chat-attach");
    const attachPrev = document.getElementById("attach-preview");
    let attached = null; // data URL
    function clearAttach() { attached = null; attachBox.hidden = true; attachFile.value = ""; }
    attachBtn.addEventListener("click", () => attachFile.click());
    document.getElementById("attach-remove").addEventListener("click", clearAttach);
    attachFile.addEventListener("change", () => {
      const f = attachFile.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const max = 1024, k = Math.min(1, max / Math.max(img.width, img.height));
          const c = document.createElement("canvas");
          c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
          attached = c.toDataURL("image/jpeg", 0.85);
          attachPrev.src = attached; attachBox.hidden = false;
        };
        img.onerror = () => addError("Cette image ne peut pas être lue.");
        img.src = reader.result;
      };
      reader.readAsDataURL(f);
    });

    // ----- options : origine du client (pub) et nouveau jour
    const srcSel = document.getElementById("sim-source");
    const adField = document.getElementById("sim-ad-field");
    const adTitle = document.getElementById("sim-ad-title");
    const newDay = document.getElementById("sim-newday");
    srcSel.addEventListener("change", () => { adField.hidden = srcSel.value === "direct"; resetChat(true); });

    function addError(text) {
      const b = document.createElement("div");
      b.className = "bubble error";
      b.innerHTML = ICON_ALERT;
      const s = document.createElement("span");
      s.textContent = text;
      b.appendChild(s);
      body.insertBefore(b, typing);
      body.scrollTop = body.scrollHeight;
    }

    function renderOrder(deal) {
      const lines = document.getElementById("order-lines");
      const total = document.getElementById("order-total");
      lines.innerHTML = "";
      if (!deal || !deal.quantity) {
        lines.innerHTML = '<p class="muted">Pas encore d\'offre.</p>';
        total.textContent = fmt(0);
        return;
      }
      const row = (a, b) => {
        const d = document.createElement("div");
        d.className = "order-line";
        const x = document.createElement("span"); x.textContent = a;
        const y = document.createElement("span"); y.textContent = b;
        d.append(x, y);
        lines.appendChild(d);
      };
      row(`${deal.quantity} x ${fmt(deal.unit_price)}`, fmt(deal.subtotal));
      (deal.bonuses || []).forEach((b) => row(b.name, fmt(b.price)));
      total.textContent = fmt(deal.total);
    }

    function setStatus(status, action) {
      const s = document.getElementById("sim-status");
      s.textContent = status;
      s.className = "badge " + (STATUS_CLASS[status] || "");
      document.getElementById("sim-action").textContent = ACTIONS[action] || "-";
    }

    async function resetChat(silent) {
      const old = convId;
      convId = null;
      body.querySelectorAll(".bubble").forEach((n) => n.remove());
      if (empty) empty.style.display = "";
      renderOrder(null);
      setStatus("Nouveau", "");
      document.getElementById("sim-sub").textContent = "en ligne";
      if (old) {
        try {
          await fetch("/agent/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ conversation_id: old }) });
        } catch (e) { /* pas grave */ }
      }
      if (!silent) input.focus();
    }

    products.forEach((btn) => btn.addEventListener("click", () => {
      products.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      productId = btn.dataset.id;
      resetChat(true);
    }));
    document.getElementById("sim-reset").addEventListener("click", () => resetChat(false));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if ((!text && !attached) || busy) return;
      busy = true; sendBtn.disabled = true;
      input.value = "";
      const image = attached;
      clearAttach();
      addBubble(text, "me", image);
      typing.classList.add("on");
      body.scrollTop = body.scrollHeight;
      try {
        const res = await fetch("/agent/chat", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            message: text, image: image, product_id: productId, conversation_id: convId,
            source: srcSel.value, ad_title: adTitle.value, force_greeting: newDay.checked,
          }),
        });
        const data = await res.json();
        if (data.conversation_id) convId = data.conversation_id;
        if (data.error) {
          addError(data.message || "Une erreur est arrivée.");
        } else if (data.manual) {
          addError("Cette conversation est en mode manuel : l'agent ne répond pas.");
        } else if (data.silent) {
          addNote(data.reason === "hors_pub"
            ? "L'agent n'a pas répondu : ce client ne vient pas d'une pub (mode « pubs seulement »)."
            : data.reason === "numero_ignore"
              ? "L'agent n'a pas répondu : ce numéro est dans ta liste à ne jamais traiter."
              : "L'agent n'a pas répondu : message jugé personnel (pas du business).");
        } else {
          (data.replies && data.replies.length ? data.replies : [data.reply]).forEach((r) => addBubble(r, "them"));
          renderOrder(data.deal);
          setStatus(data.status, data.action);
          if (data.source && data.source !== "direct") {
            document.getElementById("sim-sub").textContent = "client venu d'une pub " + (data.source === "instagram_ad" ? "Instagram" : "Facebook");
          }
        }
      } catch (err) {
        addError("Impossible de joindre le serveur. Vérifie ta connexion.");
      } finally {
        typing.classList.remove("on");
        busy = false; sendBtn.disabled = false; input.focus();
      }
    });
  }

  // ---------- QR Code WhatsApp ----------
  function initQr() {
    const zone = document.getElementById("qr-zone");
    if (!zone) return;
    const msg = document.getElementById("qr-msg");
    async function poll() {
      try {
        const r = await fetch("/connect-whatsapp/qr");
        const d = await r.json();
        const ICON_OK = '<svg class="icon" width="56" height="56" viewBox="0 0 24 24" fill="none" stroke="#25D366" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/></svg>';
        if (d.connected) {
          zone.innerHTML = "<div>" + ICON_OK + '<div style="margin-top:8px"><strong>WhatsApp connecté</strong><br>Écris-toi depuis un autre téléphone pour tester.</div></div>';
        } else if (d.available) {
          zone.innerHTML = "";
          const img = document.createElement("img");
          img.src = d.qr; img.alt = "QR Code WhatsApp";
          zone.appendChild(img);
        } else if (msg) {
          msg.textContent = d.provider === "bridge"
            ? (d.reachable ? "Un instant... le QR Code arrive dans quelques secondes."
                           : "La connexion WhatsApp est momentanément indisponible. Réessaie dans quelques minutes, ou contacte le support.")
            : "La connexion WhatsApp n'est pas encore activée. Tu peux déjà essayer ton agent dans « Tester l'agent ».";
        }
      } catch (e) { /* on réessaie */ }
    }
    poll();
    setInterval(poll, 5000);
  }

  // ---------- Afficher / cacher le mot de passe ----------
  document.querySelectorAll(".pw-toggle").forEach((btn) => btn.addEventListener("click", () => {
    const input = document.getElementById(btn.dataset.toggle);
    if (!input) return;
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.querySelector(".eye-on").hidden = show;
    btn.querySelector(".eye-off").hidden = !show;
  }));

  // ---------- Formulaire produit : aperçu de la photo ----------
  function initImageUpload() {
    const file = document.getElementById("image");
    const prev = document.getElementById("img-preview");
    if (!file || !prev) return;
    const remove = document.getElementById("remove-image");
    const btnText = document.getElementById("img-btn-text");
    file.addEventListener("change", () => {
      const f = file.files[0];
      if (!f) return;
      if (f.size > 5 * 1024 * 1024) { alert("L'image est trop lourde (5 Mo maximum)."); file.value = ""; return; }
      prev.innerHTML = "";
      const img = document.createElement("img");
      img.alt = "Nouvelle photo"; img.src = URL.createObjectURL(f);
      prev.appendChild(img);
      if (remove) remove.checked = false;
      btnText.textContent = "Changer la photo";
    });
    if (remove) remove.addEventListener("change", () => { prev.classList.toggle("removed", remove.checked); });
  }

  drawChart();
  initImageUpload();
  initSimulator();
  initQr();
})();
