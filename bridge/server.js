// Classes WhatsApp bridge — minimal Baileys sender (send-only).
// Listens ONLY on 127.0.0.1:3001. No public exposure.
// Linking: GET /qr returns a QR data-URL to scan from the BSNL phone
// (WhatsApp > Linked Devices), like WhatsApp Web. No OTP/code is requested.
// Sending: POST /send {to, text} with header X-Api-Key: <BRIDGE_API_KEY>.
//   to = group JID like "<id>@g.us" or a DM like "91xxxxxxxxxx@s.whatsapp.net".
// Auth state lives in ./auth_info on the host only. Never send anything on
// startup — only on an explicit /send call from localhost.
const http = require("http");
const fs = require("fs");
const QRCode = require("qrcode");
const { default: makeWASocket, useMultiFileAuthState, DisconnectReason } = require("@whiskeysockets/baileys");
const pino = require("pino");

const PORT = parseInt(process.env.BRIDGE_PORT || "3001", 10);
const API_KEY = process.env.BRIDGE_API_KEY || "";
const AUTH_DIR = process.env.BRIDGE_AUTH_DIR || "./auth_info";

let sock = null;
let lastQr = null;
let linked = false;
let me = null;

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  sock = makeWASocket({
    auth: state,
    logger: pino({ level: "silent" }),
    browser: ["Classes Bridge", "Chrome", "1.0"],
  });
  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", async (u) => {
    const { connection, lastDisconnect, qr } = u;
    if (qr) lastQr = qr;
    if (connection === "open") {
      linked = true;
      lastQr = null;
      me = sock.user ? sock.user.id : null;
      console.log("Bridge linked as", me);
    }
    if (connection === "close") {
      linked = false;
      const code = lastDisconnect && lastDisconnect.error && lastDisconnect.error.output
        ? lastDisconnect.error.output.statusCode : null;
      console.log("Bridge disconnected, code", code);
      if (code !== DisconnectReason.loggedOut) {
        setTimeout(start, 5000);
      } else {
        console.log("Logged out — delete auth_info and re-scan the QR to re-link.");
      }
    }
  });
}

function sendJson(res, code, obj) {
  res.writeHead(code, { "Content-Type": "application/json" });
  res.end(JSON.stringify(obj));
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.url === "/status" && req.method === "GET") {
      return sendJson(res, 200, { linked, me, hasQr: !!lastQr });
    }
    if (req.url === "/qr" && req.method === "GET") {
      if (linked) return sendJson(res, 200, { linked: true, me });
      if (!lastQr) return sendJson(res, 200, { linked: false, qr: null, note: "No QR yet — starting up, retry in a few seconds." });
      const dataUrl = await QRCode.toDataURL(lastQr);
      return sendJson(res, 200, { linked: false, qr: dataUrl });
    }
    if (req.url === "/groups" && req.method === "GET") {
      if (API_KEY && req.headers["x-api-key"] !== API_KEY) {
        return sendJson(res, 401, { ok: false, error: "bad api key" });
      }
      if (!linked || !sock) {
        return sendJson(res, 503, { ok: false, error: "not linked — scan the QR first" });
      }
      try {
        const groups = await sock.groupFetchAllParticipating();
        const list = Object.values(groups).map((g) => ({
          id: g.id,
          subject: g.subject,
          size: g.participants ? g.participants.length : null,
        }));
        return sendJson(res, 200, { ok: true, groups: list });
      } catch (e) {
        return sendJson(res, 500, { ok: false, error: String(e && e.message || e) });
      }
    }
    if (req.url === "/send" && req.method === "POST") {
      if (API_KEY && req.headers["x-api-key"] !== API_KEY) {
        return sendJson(res, 401, { ok: false, error: "bad api key" });
      }
      if (!linked || !sock) {
        return sendJson(res, 503, { ok: false, error: "not linked — scan the QR first" });
      }
      let body = "";
      req.on("data", (c) => { body += c; if (body.length > 20000) req.destroy(); });
      req.on("end", async () => {
        try {
          const { to, text } = JSON.parse(body || "{}");
          if (!to || !text) return sendJson(res, 400, { ok: false, error: "to and text required" });
          const out = await sock.sendMessage(to, { text });
          return sendJson(res, 200, { ok: true, id: out && out.key ? out.key.id : null });
        } catch (e) {
          return sendJson(res, 500, { ok: false, error: String(e && e.message || e) });
        }
      });
      return;
    }
    return sendJson(res, 404, { ok: false, error: "not found" });
  } catch (e) {
    return sendJson(res, 500, { ok: false, error: String(e && e.message || e) });
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`Classes bridge listening on 127.0.0.1:${PORT}`);
  start().catch((e) => { console.error("Bridge start failed:", e); process.exit(1); });
});
