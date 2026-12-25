import test from "node:test";
import assert from "node:assert/strict";
import { chatPhone, createHistorySync, historyMessage, isChatAddress } from "./chat_history.js";

function conversation(n, count) {
  const id = `555000${n}@c.us`;
  const chat = {
    id: { _serialized: id }, timestamp: n, rows: [],
    fetchMessages: async ({ limit }) => chat.rows.slice(-limit),
  };
  for (let i = 0; i < count; i++) {
    chat.rows.push({ id: `${n}-${i}`, timestamp: 100 + i, body: "Hi", type: "chat", from: id });
  }
  return chat;
}

test("ready imports all available chats in pages, then reconciles a missed event only once", async () => {
  const chats = Array.from({ length: 32 }, (_, i) => conversation(i, i ? 3 : 137));
  const delivered = [];
  const sync = createHistorySync({
    list: async () => chats,
    addressOf: async c => ({ from: c.id._serialized }),
    save: async thread => {
      assert.ok(thread.messages.length <= 50);
      delivered.push(...thread.messages.map(m => m.id));
      return { messages: thread.messages.length };
    },
    log: () => {},
  });
  await sync.setConnected(true);
  assert.equal(sync.state.status, "synced");
  assert.equal(delivered.length, 137 + 31 * 3);
  assert.equal(new Set(delivered).size, delivered.length);
  assert.ok(delivered.indexOf("31-2") < delivered.indexOf("0-0"));
  const total = delivered.length;
  chats[0].rows.push({ ...chats[0].rows.at(-1), id: "missed-hi", body: "New hi" });
  chats[0].timestamp++;
  await sync.run();
  await sync.run();
  assert.deepEqual(delivered.slice(total), ["missed-hi"]);
  sync.setConnected(false);
  await sync.run();
  assert.equal(sync.state.status, "idle");
  await sync.setConnected(true);
  assert.equal(sync.state.chats, chats.length);
});

test("a failed write is retried and simultaneous sync requests share the scan", async () => {
  const chat = conversation(1, 2);
  let attempts = 0;
  const sync = createHistorySync({
    list: async () => [chat], addressOf: async () => ({ from: "5550001" }),
    save: async () => {
      if (++attempts === 1) throw Object.assign(new Error("offline"), { deliveryFailed: true });
      return { messages: 2 };
    },
    log: () => {},
  });
  const first = sync.setConnected(true);
  assert.equal(sync.run(), first);
  await first;
  assert.equal(sync.state.status, "error");
  await sync.run();
  assert.equal(sync.state.status, "synced");
  assert.equal(sync.state.messages, 2);
});

test("LID mapping, groups, device sends and media retain their chat identity", async () => {
  const client = { getContactLidAndPhone: async () => [{ pn: "55512345678@c.us" }] };
  assert.equal(await chatPhone(client, "123@lid"), "55512345678");
  client.getContactLidAndPhone = async () => [];
  assert.equal(await chatPhone(client, "123@lid"), "123@lid");
  assert.equal(isChatAddress("123@g.us"), true);
  assert.equal(isChatAddress("status@broadcast"), false);
  const msg = { from: "group@g.us", author: "member@lid", timestamp: 123, type: "image", body: "" };
  const row = historyMessage(msg);
  assert.equal(row.text, "member: [Photo]");
  assert.equal(row.id, historyMessage({ ...msg }).id);
  assert.equal(historyMessage({ ...msg, fromMe: true, to: "123@lid" }).sender, "us");
});

test("late phone history is imported even if the newest message did not change", async () => {
  const chat = conversation(3, 1);
  chat.transfer = 0;
  chat.oldest = chat.rows[0].timestamp;
  let requests = 0;
  chat.syncHistory = async () => { requests++; return true; };
  const ids = new Set();
  const sync = createHistorySync({
    list: async () => [chat], addressOf: async () => ({ from: "5550003" }),
    save: async thread => { thread.messages.forEach(m => ids.add(m.id)); return { messages: 1 }; },
    log: () => {},
  });
  await sync.setConnected(true);
  chat.rows.unshift({ ...chat.rows[0], id: "earlier", timestamp: 9 });
  chat.oldest = 9;
  await sync.run();
  assert.deepEqual([...ids], ["3-0", "earlier"]);
  assert.equal(requests, 1);
});

test("a failed older-page read still delivers the cached message and remains retryable", async () => {
  const chat = conversation(4, 1);
  let failing = true;
  chat.fetchMessages = async ({ limit }) => {
    if (limit && failing) throw new Error("older history unavailable");
    return chat.rows;
  };
  const ids = [];
  const sync = createHistorySync({
    list: async () => [chat], addressOf: async () => ({ from: "5550004" }),
    save: async thread => { ids.push(thread.messages[0].id); return { messages: 1 }; }, log: () => {},
  });
  await sync.setConnected(true);
  assert.deepEqual(ids, ["4-0"]);
  assert.equal(sync.state.status, "error");
  failing = false;
  await sync.run();
  assert.equal(sync.state.status, "synced");
});

test("a chat WhatsApp never opens is given up after three tries, until it has a new message", async () => {
  const stuck = conversation(1, 2);
  let reads = 0;
  stuck.fetchMessages = async () => { reads++; throw new Error("timed out"); };
  const sync = createHistorySync({
    list: async () => [stuck, conversation(2, 2)], addressOf: async c => ({ from: c.id._serialized }),
    save: async thread => ({ messages: thread.messages.length }), log: () => {},
  });
  await sync.setConnected(true);
  await sync.run();
  assert.equal(sync.state.status, "error");
  await sync.run();
  assert.equal(sync.state.status, "synced");
  const tried = reads;
  await sync.run();
  assert.equal(reads, tried);
  stuck.timestamp++;
  await sync.run();
  assert.ok(reads > tried);
  assert.equal(sync.state.status, "synced");
});

test("protocolTimeout on fetchMessages does not fall back to unbounded fetchMessages({})", async () => {
  const calls = [];
  const chat = {
    id: { _serialized: "5550009@c.us" },
    timestamp: 99,
    fetchMessages: async (opts) => {
      calls.push(opts);
      throw new Error("Runtime.callFunctionOn timed out.");
    },
  };
  const sync = createHistorySync({
    list: async () => [chat],
    addressOf: async () => ({ from: "5550009" }),
    save: async () => ({ messages: 0 }),
    log: () => {},
  });
  await sync.setConnected(true);
  assert.equal(calls.length, 1);
  assert.equal(sync.state.status, "error");
});
