// supabase-auth.js - garde la session WhatsApp dans Supabase (table wa_auth) au lieu du disque.
// Sur un hébergeur qui efface les fichiers à chaque redémarrage, WhatsApp reste ainsi connecté (pas de nouveau QR).
// Utilise seulement l'API REST de Supabase (fetch) : aucune dépendance en plus.

const TABLE = "wa_auth";
const CHUNK = 40;

export function supabaseConfig(env = process.env) {
  const url = (env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
  const key = (env.SUPABASE_SERVICE_KEY || env.SUPABASE_KEY || "").trim();
  if (!url || !key) return null;
  return { url, key };
}

function api(cfg) {
  const headers = { apikey: cfg.key, Authorization: `Bearer ${cfg.key}`, "Content-Type": "application/json" };
  const base = `${cfg.url}/rest/v1/${TABLE}`;
  const q = (s) => encodeURIComponent(s);
  const inList = (names) => `in.(${names.map((n) => `"${String(n).replace(/(["\\])/g, "\\$1")}"`).join(",")})`;

  async function call(method, query, body, extra = {}) {
    const res = await fetch(`${base}${query}`, { method, headers: { ...headers, ...extra }, body: body ? JSON.stringify(body) : undefined });
    if (!res.ok) throw new Error(`Supabase ${method} ${res.status}: ${(await res.text()).slice(0, 160)}`);
    return method === "GET" ? res.json() : null;
  }
  return {
    async get(session, names) {
      const out = {};
      for (let i = 0; i < names.length; i += CHUNK) {
        const part = names.slice(i, i + CHUNK);
        const rows = await call("GET", `?session_id=eq.${q(session)}&key=${q(inList(part))}&select=key,value`);
        for (const r of rows) out[r.key] = r.value;
      }
      return out;
    },
    async upsert(session, entries) {
      const rows = Object.entries(entries).map(([key, value]) => ({ session_id: session, key, value, updated_at: new Date().toISOString() }));
      for (let i = 0; i < rows.length; i += 200) {
        await call("POST", "?on_conflict=session_id,key", rows.slice(i, i + 200), { Prefer: "resolution=merge-duplicates,return=minimal" });
      }
    },
    async remove(session, names) {
      for (let i = 0; i < names.length; i += CHUNK) {
        await call("DELETE", `?session_id=eq.${q(session)}&key=${q(inList(names.slice(i, i + CHUNK)))}`, null, { Prefer: "return=minimal" });
      }
    },
    async removeSession(session) { await call("DELETE", `?session_id=eq.${q(session)}`, null, { Prefer: "return=minimal" }); },
    async creds() { return call("GET", `?key=eq.creds&select=session_id,value`); },
  };
}

/** Identifiants des comptes dont WhatsApp est déjà relié (à rebrancher au démarrage). */
export async function listSessions(cfg) {
  const rows = await api(cfg).creds();
  const ids = [];
  for (const r of rows) {
    try { if (JSON.parse(r.value).registered === true) ids.push(r.session_id); } catch { /* ligne illisible : ignorée */ }
  }
  return ids;
}

export async function deleteSession(cfg, session) { await api(cfg).removeSession(session); }

/**
 * Même rôle que useMultiFileAuthState, mais dans Supabase.
 * lib = { initAuthCreds, BufferJSON, proto } fournis par Baileys.
 */
export async function useSupabaseAuthState(cfg, session, lib, log = console.error) {
  const { initAuthCreds, BufferJSON, proto } = lib;
  const db = api(cfg);
  const cache = new Map();            // copie en mémoire (lecture rapide)
  let chain = Promise.resolve();      // les écritures partent dans l'ordre
  const withRetry = async (fn) => { try { await fn(); } catch { await new Promise((r) => setTimeout(r, 800)); await fn(); } };  // un 2e essai avant d'abandonner
  const enqueue = (fn) => { chain = chain.then(() => withRetry(fn)).catch((e) => log(`[session ${session.slice(0, 8)}] écriture Supabase échouée :`, e.message)); return chain; };
  const ser = (v) => JSON.stringify(v, BufferJSON.replacer);
  const de = (s) => JSON.parse(s, BufferJSON.reviver);

  const stored = await db.get(session, ["creds"]);
  const creds = stored.creds ? de(stored.creds) : initAuthCreds();

  return {
    state: {
      creds,
      keys: {
        async get(type, ids) {
          const names = ids.map((id) => `${type}-${id}`);
          const missing = names.filter((n) => !cache.has(n));
          if (missing.length) {
            try {
              const rows = await db.get(session, missing);
              for (const n of missing) cache.set(n, rows[n] ?? null);
            } catch (e) { log(`[session ${session.slice(0, 8)}] lecture Supabase échouée :`, e.message); }
          }
          const data = {};
          ids.forEach((id, i) => {
            const raw = cache.get(names[i]);
            if (raw == null) return;
            let value = de(raw);
            if (type === "app-state-sync-key" && value) value = proto.Message.AppStateSyncKeyData.fromObject(value);
            data[id] = value;
          });
          return data;
        },
        async set(data) {
          const up = {}, del = [];
          for (const type of Object.keys(data)) {
            for (const id of Object.keys(data[type])) {
              const name = `${type}-${id}`, value = data[type][id];
              if (value) { const s = ser(value); cache.set(name, s); up[name] = s; }
              else { cache.set(name, null); del.push(name); }
            }
          }
          if (Object.keys(up).length) enqueue(() => db.upsert(session, up));
          if (del.length) enqueue(() => db.remove(session, del));
        },
      },
    },
    saveCreds: () => enqueue(() => db.upsert(session, { creds: ser(creds) })),
    flush: () => chain,
  };
}
