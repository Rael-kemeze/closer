// Pont WhatsApp de CLOSER AI avec Baileys : UNE SESSION PAR COMPTE (un QR Code par client).
// Lancer :  npm install && npm start
//
// Toutes les routes (sauf /health) exigent l'en-tête  X-Bridge-Token  (valeur BRIDGE_TOKEN du .env de Flask).
//   GET  /health
//   GET  /status?session=ID  -> { status: "connected|disconnected|qr", connected, ready, qr }
//   GET  /qr?session=ID      -> { qr: "data:image/png;base64,..." | null, ready, connected, status }
//   POST /send               -> { session, to, text }  (ou message)
//   POST /disconnect         -> { session }  : débranche ce compte, supprime sa session, prépare un nouveau QR
// "session" = identifiant du compte (Flask l'envoie). Chaque message reçu est transmis à Flask avec ce même identifiant.
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";
import express from "express";
import pino from "pino";
import QRCode from "qrcode";
import * as baileys from "@whiskeysockets/baileys";
import { deleteSession, listSessions, supabaseConfig, useSupabaseAuthState } from "./supabase-auth.js";

// ---- lecteur de .env : celui du pont, puis celui du projet (là où Flask garde BRIDGE_TOKEN)
const here = path.dirname(fileURLToPath(import.meta.url));
for (const file of [path.join(here, ".env"), path.join(here, "..", ".env")]) {
  try {
    for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*$/);
      if (m && !line.trim().startsWith("#") && process.env[m[1]] === undefined) process.env[m[1]] = m[2].replace(/^["']|["']$/g, "");
    }
  } catch { /* pas de fichier : valeurs par défaut */ }
}

// ---- Baileys : compatible v6 (CommonJS) et v7 (ES module)
const pick = (n) => baileys[n] ?? baileys.default?.[n];
let makeWASocket = baileys.default;
if (typeof makeWASocket !== "function") makeWASocket = makeWASocket?.default;
if (typeof makeWASocket !== "function") makeWASocket = baileys.makeWASocket;
const useMultiFileAuthState = pick("useMultiFileAuthState");
const DisconnectReason = pick("DisconnectReason") || { loggedOut: 401 };
const downloadMediaMessage = pick("downloadMediaMessage");
const fetchLatestBaileysVersion = pick("fetchLatestBaileysVersion");

// ---- réglages
const PORT = Number(process.env.PORT || 3001);
const HOST = process.env.HOST || (process.env.RENDER ? "0.0.0.0" : "127.0.0.1");
const FLASK_WEBHOOK = process.env.FLASK_WEBHOOK_URL || process.env.FLASK_WEBHOOK || "http://127.0.0.1:5000/webhook/whatsapp";
const AUTH_ROOT = path.resolve(here, process.env.AUTH_DIR || "./auth_info");
const TOKEN = (process.env.BRIDGE_TOKEN || "").trim();
// AUTH_STORE=supabase : la session WhatsApp est gardée dans Supabase (table wa_auth) et survit aux redémarrages de l'hébergeur.
const SB = (process.env.AUTH_STORE || "file").toLowerCase() === "supabase" ? supabaseConfig() : null;
if ((process.env.AUTH_STORE || "").toLowerCase() === "supabase" && !SB) {
  console.error("AUTH_STORE=supabase mais SUPABASE_URL / SUPABASE_SERVICE_KEY manquent."); process.exit(1);
}
process.on("unhandledRejection", (e) => console.error("Erreur non gérée :", e?.message || e));
process.on("uncaughtException", (e) => console.error("Exception :", e?.message || e));
const MAX_SESSIONS = Number(process.env.MAX_SESSIONS || 10);
const ONLY = (process.env.ONLY_NUMBERS || "").split(",").map((s) => s.replace(/\D/g, "")).filter(Boolean);
const STARTED = Math.floor(Date.now() / 1000);
const logger = pino({ level: "silent" });
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (!TOKEN) {
  console.error("BRIDGE_TOKEN introuvable. Lance d'abord Flask une fois (python app.py) : il le crée dans .env. Puis relance le pont.");
  process.exit(1);
}

// ---- une session WhatsApp = un compte
class Session {
  constructor(id) {
    this.id = id; this.dir = path.join(AUTH_ROOT, id);
    this.status = "disconnected"; this.qr = null; this.sock = null;
    this.gen = 0; this.retries = 0; this.timer = null; this.jids = {}; this.disposed = false;
  }
  async wipe() {  // efface la session de ce compte (disque ou Supabase)
    fs.rmSync(this.dir, { recursive: true, force: true });
    if (SB) { try { await deleteSession(SB, this.id); } catch (e) { this.log("Effacement Supabase échoué :", e.message); } }
  }
  log(...a) { console.log(`[${this.id.slice(0, 8)}]`, ...a); }

  scheduleReconnect(reason) {
    if (this.timer || this.disposed) return;
    const delay = Math.min(3000 * 2 ** Math.min(this.retries, 3), 24000); // 3 s, 6 s, 12 s, 24 s max
    this.retries += 1;
    this.log(`Reconnexion dans ${Math.round(delay / 1000)} s (${reason})`);
    this.timer = setTimeout(() => { this.timer = null; this.connect().catch((e) => this.fail(e)); }, delay);
  }
  fail(e) { console.error(`[${this.id.slice(0, 8)}] Démarrage impossible :`, e.message); this.scheduleReconnect("erreur"); }

  async connect() {
    if (this.disposed) return;
    const gen = ++this.gen;
    if (this.sock) { try { this.sock.end(undefined); } catch { /* déjà fermé */ } }
    const { state, saveCreds } = SB
      ? await useSupabaseAuthState(SB, this.id, { initAuthCreds: pick("initAuthCreds"), BufferJSON: pick("BufferJSON"), proto: pick("proto") })
      : await useMultiFileAuthState(this.dir);
    let version;
    try {
      if (fetchLatestBaileysVersion) version = (await Promise.race([fetchLatestBaileysVersion(), sleep(3000).then(() => null)]))?.version;
    } catch { /* version par défaut */ }
    const sock = makeWASocket({ ...(version ? { version } : {}), auth: state, logger, printQRInTerminal: false, browser: ["CLOSER AI", "Chrome", "1.0"] });
    this.sock = sock;
    sock.ev.on("creds.update", saveCreds);

    sock.ev.on("connection.update", async (u) => {
      if (gen !== this.gen) return; // événement d'une ancienne connexion
      const { connection, lastDisconnect, qr } = u;
      if (qr) {
        this.qr = await QRCode.toDataURL(qr); this.status = "qr";
        this.log("QR Code prêt");
      }
      if (connection === "open") {
        this.status = "connected"; this.qr = null; this.retries = 0;
        this.log("WhatsApp connecté");
      } else if (connection === "close") {
        this.status = "disconnected"; this.qr = null;
        const code = lastDisconnect?.error?.output?.statusCode;
        if (code === DisconnectReason.loggedOut) {
          this.log("Session fermée depuis le téléphone : nouveau QR Code");
          await this.wipe();
          this.retries = 0;
          this.scheduleReconnect("déconnecté");
        } else if (code === (DisconnectReason.connectionReplaced ?? 440)) {
          // Une autre instance a repris cette session (ex : redéploiement) : on la laisse faire, sans se battre pour elle
          this.log("Session reprise par une autre instance : arrêt de celle-ci");
          this.disposed = true; sessions.delete(this.id);
        } else if (!state.creds?.registered && this.retries >= 4) {
          // QR jamais scanné : on arrête (la session redémarre quand le client rouvre la page Connecter WhatsApp)
          this.log("QR non scanné : session mise en pause");
          if (SB) await this.wipe();
          this.dispose();
        } else {
          this.scheduleReconnect(`code ${code ?? "inconnu"}`);
        }
      }
    });

    sock.ev.on("messages.upsert", ({ messages, type }) => {
      if (gen !== this.gen || type !== "notify") return;
      for (const m of messages) this.handleIncoming(m).catch((e) => console.error("Erreur message :", e.message));
    });
  }

  dispose() {
    this.disposed = true;
    if (this.timer) { clearTimeout(this.timer); this.timer = null; }
    this.gen += 1;
    try { this.sock?.end(undefined); } catch { /* ok */ }
    sessions.delete(this.id);
  }

  async handleIncoming(m) {
    const jid = m.key?.remoteJid || "";
    if (!m.message || m.key.fromMe || jid === "status@broadcast" || jid.endsWith("@g.us") || jid.endsWith("@newsletter") || jid.endsWith("@broadcast")) return;
    const ts = Number(m.messageTimestamp?.low ?? m.messageTimestamp ?? 0);
    if (ts && ts < STARTED - 120) return; // anciens messages : pas de réponse
    const number = String(m.key.remoteJidAlt || m.key.senderPn || jid).replace(/@.*/, "").replace(/:\d+$/, "");
    if (ONLY.length && !ONLY.some((n) => number.endsWith(n.slice(-9)))) return;
    this.jids[number] = jid;

    const msg = unwrap(m.message);
    const ctx = (msg.extendedTextMessage || msg.imageMessage || {}).contextInfo;
    const text = msg.conversation || msg.extendedTextMessage?.text || msg.imageMessage?.caption || "";
    const out = { from: number, id: m.key.id, timestamp: ts };
    let imageBase64 = null;
    if (msg.imageMessage) {
      try {
        const buf = await downloadMediaMessage(m, "buffer", {}, { logger, reuploadRequest: this.sock.updateMediaMessage });
        imageBase64 = Buffer.from(buf).toString("base64");
        out.type = "image";
        out.image = { caption: text, data_url: `data:${msg.imageMessage.mimetype || "image/jpeg"};base64,${imageBase64}` };
      } catch (e) { console.error("Image illisible :", e.message); out.type = "text"; out.text = { body: text || "[image]" }; }
    } else if (msg.audioMessage) {
      out.type = "audio";
    } else if (text) {
      out.type = "text"; out.text = { body: text };
    } else {
      return;
    }
    const ad = ctx?.externalAdReply; // pub Facebook / Instagram "Click to WhatsApp"
    if (ad) out.referral = { source_type: "ad", headline: ad.title || "", body: ad.body || "", source_url: ad.sourceUrl || "", source_id: ad.sourceId || "" };

    const payload = {
      session: this.id,
      entry: [{ changes: [{ value: { contacts: [{ profile: { name: m.pushName || "Prospect" } }], messages: [out] } }] }],
      from: number, message: text, type: out.type, image_base64: imageBase64, message_id: m.key.id, timestamp: ts,
    };
    this.log("Message reçu de", number, "->", out.type === "text" ? text.slice(0, 60) : out.type);
    try {
      const r = await fetch(FLASK_WEBHOOK, { method: "POST", headers: { "Content-Type": "application/json", "X-Bridge-Token": TOKEN }, body: JSON.stringify(payload) });
      if (!r.ok) { console.error("Flask a répondu", r.status); return; }
      let body = null;
      try { body = JSON.parse(await r.text()); } catch { /* réponse simple "ok" */ }
      if (body && typeof body.reply === "string" && body.reply.trim()) await this.sendText(number, body.reply);
    } catch (e) { console.error("Flask injoignable :", e.message); }
  }

  async sendText(to, text) {
    if (!this.sock || this.status !== "connected") throw new Error("WhatsApp n'est pas connecté pour ce compte");
    const num = String(to || "").replace(/\D/g, "");
    const jid = this.jids[num] || `${num}@s.whatsapp.net`;
    try { await this.sock.sendPresenceUpdate("composing", jid); await sleep(Math.min(300 + text.length * 25, 2500)); } catch { /* pas grave */ }
    await this.sock.sendMessage(jid, { text });
    try { await this.sock.sendPresenceUpdate("paused", jid); } catch { /* pas grave */ }
  }

  async logout() {
    try { await this.sock?.logout(); } catch { /* déjà déconnecté */ }
    await this.wipe();
    this.status = "disconnected"; this.qr = null; this.retries = 0;
    if (this.timer) { clearTimeout(this.timer); this.timer = null; }
    setTimeout(() => this.connect().catch((e) => this.fail(e)), 1000);
  }
}

function unwrap(message) {
  let m = message;
  for (let i = 0; i < 4 && m; i++) {
    const inner = m.ephemeralMessage?.message || m.viewOnceMessage?.message || m.viewOnceMessageV2?.message || m.documentWithCaptionMessage?.message;
    if (!inner) break;
    m = inner;
  }
  return m || {};
}

const sessions = new Map();
function getSession(id, create = true) {
  if (!ID_RE.test(id || "")) { const e = new Error("session invalide"); e.http = 400; throw e; }
  let s = sessions.get(id);
  if (!s && create) {
    if (sessions.size >= MAX_SESSIONS) { const e = new Error("nombre maximum de comptes WhatsApp atteint"); e.http = 503; throw e; }
    s = new Session(id); sessions.set(id, s);
    s.connect().catch((e) => s.fail(e));
  }
  return s;
}

// ---- serveur HTTP
const app = express();
app.use(express.json({ limit: "1mb" }));
app.get("/health", (req, res) => res.json({ ok: true, sessions: sessions.size }));

app.use((req, res, next) => { // jeton obligatoire pour tout le reste
  const given = String(req.headers["x-bridge-token"] || "");
  const a = Buffer.from(given), b = Buffer.from(TOKEN);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    console.error(`Jeton refuse : recu ${a.length} caracteres, attendu ${b.length} (${req.method} ${req.path})`);
    return res.status(401).json({ ok: false, error: "jeton invalide" });
  }
  next();
});
const wrap = (fn) => async (req, res) => {
  try { await fn(req, res); } catch (e) { res.status(e.http || 500).json({ ok: false, error: e.message }); }
};
const sid = (req) => String(req.query.session || req.body?.session || "");
app.get("/status", wrap((req, res) => {
  const s = getSession(sid(req));
  res.json({ status: s.status, connected: s.status === "connected", ready: s.status === "connected", qr: !!s.qr });
}));
app.get("/qr", wrap((req, res) => {
  const s = getSession(sid(req));
  res.json({ qr: s.qr, ready: s.status === "connected", connected: s.status === "connected", status: s.status });
}));
app.post("/send", wrap(async (req, res) => {
  const text = req.body.text ?? req.body.message;
  if (!req.body.to || !text) return res.status(400).json({ ok: false, error: "to et text sont obligatoires" });
  const s = getSession(sid(req), false);
  if (!s) throw Object.assign(new Error("session inconnue : le client doit d'abord connecter son WhatsApp"), { http: 404 });
  await s.sendText(req.body.to, String(text));
  res.json({ ok: true });
}));
const disconnect = wrap(async (req, res) => {
  const s = getSession(sid(req));
  await s.logout();
  res.json({ ok: true });
});
app.post("/disconnect", disconnect);
app.post("/logout", disconnect);

app.listen(PORT, HOST, async () => {
  console.log(`Bridge Baileys en écoute sur http://localhost:${PORT}` + (SB ? " (sessions dans Supabase)" : ""));
  // Au démarrage : on rebranche tous les comptes déjà connectés
  try {
    if (SB) {
      // Supabase peut mettre quelques secondes à répondre au démarrage : on réessaie avant d'abandonner
      for (let essai = 1; essai <= 6; essai++) {
        try {
          for (const id of await listSessions(SB)) {
            if (!ID_RE.test(id)) continue;
            try { getSession(id); console.log(`[${id.slice(0, 8)}] session restaurée depuis Supabase`); } catch (e) { console.error(e.message); }
          }
          return;
        } catch (e) {
          console.error(`Restauration des sessions (essai ${essai}/6) :`, e.message);
          await sleep(10000);
        }
      }
      return;
    }
    fs.mkdirSync(AUTH_ROOT, { recursive: true });
    for (const d of fs.readdirSync(AUTH_ROOT, { withFileTypes: true })) {
      if (d.isDirectory() && ID_RE.test(d.name) && fs.existsSync(path.join(AUTH_ROOT, d.name, "creds.json"))) {
        try { getSession(d.name); } catch (e) { console.error(e.message); }
      }
    }
    if (fs.existsSync(path.join(AUTH_ROOT, "creds.json"))) console.log("Ancienne session unique détectée dans auth_info : elle n'est plus utilisée, chaque compte rescanne son QR.");
  } catch (e) { console.error("Restauration des sessions :", e.message); }
});
