import { createHash } from "node:crypto";
import pkg from "whatsapp-web.js";

const PAGE_SIZE = 50;
const MAX_TRIES = 3;
const MAX_HISTORY_LIMIT = 400;
const MEDIA_LABELS = {
  audio: "Voice note", ptt: "Voice note", image: "Photo", video: "Video",
  sticker: "Sticker", document: "Document", location: "Location",
  vcard: "Contact", multi_vcard: "Contacts", poll_creation: "Poll",
  revoked: "Message deleted",
};

export function isChatAddress(address) {
  return typeof address === "string" && /@(c\.us|lid|g\.us)$/.test(address);
}

export async function chatPhone(client, address, contact) {
  if (address.endsWith("@g.us")) return address;
  if (address.endsWith("@c.us")) return address.split("@")[0];
  if (contact?.id?.server === "c.us") return contact.id.user;
  const [pair] = await client.getContactLidAndPhone([address]).catch(() => []);
  if (pair?.pn && /^\d+@(c\.us|s\.whatsapp\.net)$/.test(pair.pn)) return pair.pn.split("@")[0];
  const number = String(contact?.number || "").replace(/\D/g, "");
  if (number && number !== address.split("@")[0]) return number;
  // An unresolved LID must retain its suffix so the reply gate recognises it.
  return address;
}

export function messageId(msg) {
  if (typeof msg.id === "string") return msg.id;
  if (msg.id?._serialized) return msg.id._serialized;
  const address = msg.fromMe ? msg.to : msg.from;
  if (msg.id?.id) return [msg.fromMe, address, msg.id.id].join("_");
  const fields = [address, !!msg.fromMe, msg.author, msg.timestamp, msg.type, msg.body];
  return "fallback-" + createHash("sha256").update(JSON.stringify(fields)).digest("hex");
}

export function historyMessage(msg) {
  const label = MEDIA_LABELS[msg.type];
  if (!msg.timestamp || (!msg.body && !label)) return null;
  const voice = msg.type === "ptt" || msg.type === "audio";
  let text = msg.body || (voice ? label : `[${label}]`);
  if (!msg.fromMe && msg.author && msg.from?.endsWith("@g.us")) {
    text = `${msg._data?.notifyName || msg.author.split("@")[0]}: ${text}`;
  }
  return {
    id: messageId(msg), sender: msg.fromMe ? "us" : "them",
    type: voice ? "audio" : "text", text,
    at: new Date(msg.timestamp * 1000).toISOString(),
  };
}

export async function listChats(client) {
  // getChats() hydrates every group and channel. A single unavailable group
  // can reject that entire call. Read just the chat index used by the pinned
  // library, then use its normal Chat.fetchMessages for each conversation.
  let chats;
  try {
    const index = await client.pupPage.evaluate(() =>
      window.require("WAWebCollections").Chat.getModelsArray().map(c => ({
        id: { _serialized: c.id._serialized, user: c.id.user, server: c.id.server },
        formattedTitle: c.formattedTitle, t: c.t,
        lastKey: c.lastReceivedKey?._serialized,
        oldest: c.msgs?.getModelsArray?.()[0]?.t,
        transfer: c.endOfHistoryTransferType,
      }))
    );
    chats = index.map(row => Object.assign(new pkg.Chat(client, row), {
      lastKey: row.lastKey, oldest: row.oldest, transfer: row.transfer,
    }));
  } catch {
    chats = await client.getChats();
  }
  return chats.filter(c => isChatAddress(c.id?._serialized))
    .sort((a, b) => (b.timestamp || 0) - (a.timestamp || 0));
}

export async function threadAddress(client, chat) {
  const address = chat.id._serialized;
  const contact = address.endsWith("@lid") ? await chat.getContact().catch(() => null) : null;
  return { from: await chatPhone(client, address, contact), name: chat.name || contact?.pushname || null };
}

// One worker per linked session. Visit every chat's latest page before
// fetching its older pages, so a long thread cannot hide a friend's new chat.
export function createHistorySync({ list, addressOf, save, log }) {
  const state = { status: "idle", messages: 0, chats: 0, total: 0, error: null };
  const checkpoints = new Map();
  const requestedHistory = new Set();
  const failedTries = new Map();
  let generation = 0;
  let connected = false;
  let running = null;
  let scanningAll = false;
  let rescanAll = false;

  async function scan(session) {
    const chats = await list();
    if (session !== generation) return;
    const queue = [];
    for (const chat of chats) {
      const key = chat.id._serialized;
      const lastKey = chat.lastKey || (chat.lastMessage && messageId(chat.lastMessage));
      const stamp = chat.timestamp || lastKey ? [chat.timestamp, lastKey, chat.transfer].join("/") : null;
      const previous = checkpoints.get(key);
      const olderArrived = chat.oldest && previous?.oldest && chat.oldest < previous.oldest;
      const transferChanged = previous && previous.transfer !== chat.transfer;
      if (stamp && previous?.stamp === stamp && !olderArrived) continue;
      queue.push({ chat, key, stamp, stopAt: olderArrived || transferChanged ? null : previous?.tip, limit: PAGE_SIZE });
    }
    if (!queue.length) {
      state.status = "synced";
      state.error = null;
      return;
    }
    Object.assign(state, { status: "syncing", messages: 0, chats: 0, total: queue.length, error: null });
    let failures = 0;
    for (const job of queue) {
      if (session !== generation) return;
      try {
        let msgs;
        let historyError;
        try {
          msgs = await job.chat.fetchMessages({ limit: job.limit });
        } catch (err) {
          // Loading *earlier* history can fail even when the newest messages
          // are already in the linked device's cache. Never fall back to an
          // unbounded fetch when Chrome already timed out on protocolTimeout.
          if (/timed out|protocolTimeout/i.test(err?.message || "")) throw err;
          historyError = err;
          msgs = await job.chat.fetchMessages({});
        }
        if (session !== generation) return;
        job.address ??= await addressOf(job.chat);
        const ids = msgs.map(messageId);
        job.tip ??= ids.at(-1);
        const stop = job.stopAt ? ids.indexOf(job.stopAt) : -1;
        const before = job.before ? ids.indexOf(job.before) : -1;
        const batch = msgs.slice(stop + 1, before >= 0 ? before : msgs.length)
          .map(historyMessage).filter(Boolean);
        for (let end = batch.length; end > 0; end -= PAGE_SIZE) {
          if (session !== generation) return;
          const result = await save({ ...job.address, messages: batch.slice(Math.max(0, end - PAGE_SIZE), end) });
          if (session !== generation) return;
          state.messages += result.messages;
        }
        if (historyError) throw historyError;
        if (stop < 0 && msgs.length >= job.limit && job.limit < MAX_HISTORY_LIMIT) {
          job.before = ids[0];
          job.limit = Math.min(MAX_HISTORY_LIMIT, job.limit * 2);
          queue.push(job);
        } else {
          // A newly linked device may receive earlier history from the phone
          // after the first pass. The chat index flags that transfer.
          if (job.chat.transfer === 0 && !requestedHistory.has(job.key)) {
            await job.chat.syncHistory();
            if (session !== generation) return;
            requestedHistory.add(job.key);
          }
          checkpoints.set(job.key, {
            stamp: job.tip ? job.stamp : null, tip: job.tip, transfer: job.chat.transfer,
            oldest: Math.min(job.chat.oldest ?? Infinity, msgs[0]?.timestamp ?? Infinity,
              checkpoints.get(job.key)?.oldest ?? Infinity),
          });
          state.chats++;
        }
      } catch (err) {
        if (session !== generation) return;
        log("Chat sync failed:", err.message);
        // A backend outage affects every chat. Retry from the last acknowledged
        // checkpoint on the next pass instead of timing out once per thread.
        if (err.deliveryFailed) throw err;
        const tries = (failedTries.get(job.key) ?? 0) + 1;
        failedTries.set(job.key, tries);
        if (tries < MAX_TRIES) {
          failures++;
          continue;
        }
        // WhatsApp never answers for this chat: leave it until its next message
        // instead of reporting "syncing" forever.
        checkpoints.set(job.key, { ...checkpoints.get(job.key), stamp: job.stamp, transfer: job.chat.transfer });
        state.chats++;
      }
    }
    if (failures) throw new Error(`Could not read ${failures} chat(s). Retrying automatically.`);
    state.status = "synced";
  }

  function run(full = false) {
    if (!connected) return;
    if (running) {
      if (full && !scanningAll) rescanAll = true;
      return running;
    }
    scanningAll = full || !checkpoints.size;
    if (full) {
      checkpoints.clear();
      requestedHistory.clear();
      failedTries.clear();
    }
    const session = generation;
    running = scan(session).catch(err => {
      if (session === generation) {
        Object.assign(state, { status: "error", error: err.message });
        log("History sync:", err.message);
      }
    }).finally(() => {
      running = null;
      if (connected && (session !== generation || rescanAll)) {
        const full = rescanAll;
        rescanAll = false;
        run(full);
      }
    });
    return running;
  }

  function setConnected(value) {
    generation++;
    connected = value;
    rescanAll = false;
    checkpoints.clear();
    requestedHistory.clear();
    failedTries.clear();
    Object.assign(state, { status: value ? "syncing" : "idle", chats: 0, total: 0, messages: 0, error: null });
    if (value) return run();
  }

  return { state, run, setConnected };
}
