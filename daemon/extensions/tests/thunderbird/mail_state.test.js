// Tests of `mail_state` collection in the Thunderbird extension (spec §7.6) on a fake `messenger`.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import {
  MAX_ACCOUNTS,
  MAX_DATE_YEAR,
  MAX_EMAIL_CHARS,
  MAX_MESSAGE_ID_CHARS,
  MAX_MESSAGES,
  MAX_TEXT_CHARS,
  MIN_DATE_YEAR,
  ACCOUNT_ID_PATTERN,
  collectMailState,
  isInbox,
  truncateText,
} from "../../thunderbird/lib/mail_state.js";
import { header, inboxFolder, makeMessenger, standardScenario } from "./fakes.js";

const FIXTURE = JSON.parse(
  readFileSync(new URL("./fixtures/mail_state.json", import.meta.url), "utf8"),
);

/** Scenario with a single account `account1` and the given unread messages in the Inbox. */
function singleAccount(messages, { unread = messages.length, account = {} } = {}) {
  const inbox = inboxFolder("account1");
  return {
    accounts: [
      {
        id: "account1",
        name: "Praca",
        identities: [{ email: "praca@example.invalid" }],
        ...account,
      },
    ],
    inboxes: { account1: inbox },
    folderInfo: { [inbox.id]: { unreadMessageCount: unread } },
    pages: { [inbox.id]: { id: null, messages: messages.map((m) => ({ ...m, folder: inbox })) } },
  };
}

describe("constants", () => {
  it("match the daemon's values", () => {
    assert.equal(MAX_ACCOUNTS, 100);
    assert.equal(MAX_MESSAGES, 50);
    assert.equal(MAX_TEXT_CHARS, 300);
    assert.equal(MAX_MESSAGE_ID_CHARS, 998);
    assert.equal(MAX_EMAIL_CHARS, 320);
    assert.equal(ACCOUNT_ID_PATTERN.source, "^[A-Za-z0-9_.-]{1,64}$");
    assert.equal(ACCOUNT_ID_PATTERN.flags, "");
    assert.equal(MIN_DATE_YEAR, 1);
    assert.equal(MAX_DATE_YEAR, 9998);
  });
});

describe("truncateText and isInbox", () => {
  it("truncateText cuts to code points, a non-string gives empty", () => {
    assert.equal(truncateText("abc", 2), "ab");
    assert.equal(truncateText("abc"), "abc");
    assert.equal(truncateText(undefined), "");
    assert.equal(truncateText(null), "");
    assert.equal(truncateText(5), "");
    assert.equal(truncateText("😀😀", 1), "😀");
  });

  it("isInbox only for a specialUse array containing inbox", () => {
    assert.equal(isInbox({ specialUse: ["inbox"] }), true);
    assert.equal(isInbox({ specialUse: ["junk", "inbox"] }), true);
    assert.equal(isInbox({ specialUse: ["junk"] }), false);
    assert.equal(isInbox({ specialUse: "inbox" }), false);
    assert.equal(isInbox({}), false);
    assert.equal(isInbox(undefined), false);
    assert.equal(isInbox(null), false);
  });
});

describe("collectMailState", () => {
  it("the standard scenario gives the fixture and only the needed queries", async () => {
    const messenger = makeMessenger(standardScenario());
    const state = await collectMailState(messenger);

    assert.deepEqual(state, FIXTURE);
    assert.deepEqual(messenger.calls.accountsList, [false]);
    assert.deepEqual(messenger.calls.foldersQuery, [
      { accountId: "account1", specialUse: ["inbox"] },
      { accountId: "account2", specialUse: ["inbox"] },
    ]);
    assert.deepEqual(messenger.calls.messagesQuery, [
      { folderId: "account1://INBOX", unread: true },
      { folderId: "account2://INBOX", unread: true },
    ]);
    assert.deepEqual(messenger.calls.continueList, ["list-1"]);
  });

  it("empty first page with a non-empty id: messages from further pages", async () => {
    const scenario = singleAccount([], { unread: 1 });
    scenario.pages["account1://INBOX"].id = "list-9";
    scenario.continued = {
      "list-9": { id: null, messages: [header(5, { folder: inboxFolder("account1") })] },
    };
    const state = await collectMailState(makeMessenger(scenario));
    assert.deepEqual(
      state.messages.map((m) => m.tb_id),
      [5],
    );
  });

  it("60 unread: the 50 newest in descending order", async () => {
    const messages = Array.from({ length: 60 }, (_, i) =>
      header(i + 1, { date: new Date(Date.UTC(2026, 9, 1, 0, i)) }),
    );
    const state = await collectMailState(makeMessenger(singleAccount(messages)));
    assert.equal(state.messages.length, 50);
    assert.deepEqual(
      state.messages.map((m) => m.tb_id),
      Array.from({ length: 50 }, (_, i) => 60 - i),
    );
  });

  it("date tie: ordered by account_id, then message_id", async () => {
    const date = new Date(Date.UTC(2026, 9, 1, 12, 0));
    const inbox1 = inboxFolder("account1");
    const inbox2 = inboxFolder("account2");
    const scenario = {
      accounts: [
        { id: "account2", name: "B", identities: [{ email: "b@example.invalid" }] },
        { id: "account1", name: "A", identities: [{ email: "a@example.invalid" }] },
      ],
      inboxes: { account1: inbox1, account2: inbox2 },
      folderInfo: { [inbox1.id]: { unreadMessageCount: 2 }, [inbox2.id]: { unreadMessageCount: 1 } },
      pages: {
        [inbox1.id]: {
          id: null,
          messages: [
            header(2, { messageId: "z@example.invalid", date }),
            header(1, { messageId: "a@example.invalid", date }),
          ],
        },
        [inbox2.id]: { id: null, messages: [header(3, { messageId: "a@example.invalid", date })] },
      },
    };
    const state = await collectMailState(makeMessenger(scenario));
    assert.deepEqual(
      state.messages.map((m) => [m.account_id, m.message_id]),
      [
        ["account1", "a@example.invalid"],
        ["account1", "z@example.invalid"],
        ["account2", "a@example.invalid"],
      ],
    );
    assert.deepEqual(
      state.accounts.map((a) => a.id),
      ["account2", "account1"],
    );
  });

  it("skips messages with an invalid Message-ID or date", async () => {
    const messages = [
      header(1, { messageId: "" }),
      header(2, { messageId: "x".repeat(999) }),
      header(3, { messageId: "<>" }),
      header(4, { date: new Date("x") }),
      header(5, { date: new Date(Date.UTC(9999, 11, 31, 23, 30)) }),
      header(6, { date: new Date(253402300800000) }),
      header(7, { date: "2026-10-01T00:00:00Z" }),
      header(0),
      header("10"),
      header(8, { messageId: "y".repeat(998) }),
      header(9, { messageId: `<${"w".repeat(998)}>` }),
    ];
    const state = await collectMailState(makeMessenger(singleAccount(messages)));
    assert.deepEqual(state.messages.map((m) => m.tb_id).sort(), [8, 9]);
  });

  it("year 1 is accepted, year 0 is not", async () => {
    const year1 = new Date(0);
    year1.setUTCFullYear(1);
    const year0 = new Date(0);
    year0.setUTCFullYear(0);
    const messages = [header(1, { date: year1 }), header(2, { date: year0 })];
    const state = await collectMailState(makeMessenger(singleAccount(messages)));
    assert.deepEqual(
      state.messages.map((m) => m.tb_id),
      [1],
    );
    assert.equal(state.messages[0].date, "0001-01-01T00:00:00.000Z");
  });

  it("strips one pair of brackets from the Message-ID", async () => {
    const messages = [
      header(1, { messageId: "<a@example.invalid>", date: new Date(Date.UTC(2026, 0, 2)) }),
      header(2, { messageId: "b@example.invalid", date: new Date(Date.UTC(2026, 0, 1)) }),
      header(3, { messageId: "<<c@example.invalid>>", date: new Date(Date.UTC(2025, 0, 1)) }),
    ];
    const state = await collectMailState(makeMessenger(singleAccount(messages)));
    assert.deepEqual(
      state.messages.map((m) => m.message_id),
      ["a@example.invalid", "b@example.invalid", "<c@example.invalid>"],
    );
  });

  it("truncates subject and sender to 300 code points without splitting surrogates", async () => {
    const messages = [
      header(1, { subject: "a".repeat(301), author: "b".repeat(400) }),
      header(2, { subject: `${"a".repeat(299)}😀x` }),
    ];
    const state = await collectMailState(makeMessenger(singleAccount(messages)));
    const byId = Object.fromEntries(state.messages.map((m) => [m.tb_id, m]));
    assert.equal(byId[1].subject, "a".repeat(300));
    assert.equal(byId[1].from, "b".repeat(300));
    assert.equal(byId[2].subject, `${"a".repeat(299)}😀`);
    assert.equal(byId[2].subject.isWellFormed(), true);
  });

  it("counter 0, -1 or a missing field: no messages.query and zero", async () => {
    for (const info of [{ unreadMessageCount: 0 }, { unreadMessageCount: -1 }, {}]) {
      const scenario = singleAccount([header(1)]);
      scenario.folderInfo["account1://INBOX"] = info;
      const messenger = makeMessenger(scenario);
      const state = await collectMailState(messenger);
      assert.deepEqual(state.unread_counts, { account1: 0 });
      assert.deepEqual(state.messages, []);
      assert.deepEqual(messenger.calls.messagesQuery, []);
    }
  });

  it("a non-integer or non-number counter gives 0", async () => {
    for (const value of [1.5, "3", null, Number.NaN]) {
      const scenario = singleAccount([header(1)]);
      scenario.folderInfo["account1://INBOX"] = { unreadMessageCount: value };
      const state = await collectMailState(makeMessenger(scenario));
      assert.deepEqual(state.unread_counts, { account1: 0 });
    }
  });

  it("skips an account without an address, with too long an address, with a bad id or without an Inbox", async () => {
    const cases = [
      { identities: [] },
      { identities: undefined },
      { identities: [{ email: "   " }] },
      { identities: [{ email: `${"a".repeat(309)}@example.inv` }] },
      { id: "a/b" },
      { id: "x".repeat(65) },
    ];
    for (const account of cases) {
      const scenario = singleAccount([header(1)], { account });
      if (account.id) scenario.inboxes[account.id] = inboxFolder("account1");
      const state = await collectMailState(makeMessenger(scenario));
      assert.deepEqual(state, { accounts: [], unread_counts: {}, messages: [] }, JSON.stringify(account));
    }
    const noInbox = singleAccount([header(1)]);
    noInbox.inboxes = {};
    const messenger = makeMessenger(noInbox);
    assert.deepEqual(await collectMailState(messenger), {
      accounts: [],
      unread_counts: {},
      messages: [],
    });
    assert.deepEqual(messenger.calls.getFolderInfo, []);
  });

  it("a 320-character address is accepted", async () => {
    const email = `${"a".repeat(320 - "@example.invalid".length)}@example.invalid`;
    const scenario = singleAccount([], { account: { identities: [{ email }] }, unread: 0 });
    const state = await collectMailState(makeMessenger(scenario));
    assert.equal(state.accounts[0].email, email);
  });

  it("a missing account name gives an empty string, a long one is truncated", async () => {
    for (const [name, expected] of [
      [undefined, ""],
      ["n".repeat(301), "n".repeat(300)],
    ]) {
      const scenario = singleAccount([], { account: { name }, unread: 0 });
      const state = await collectMailState(makeMessenger(scenario));
      assert.equal(state.accounts[0].name, expected);
    }
  });

  it("101 accounts: the first 100", async () => {
    const accounts = [];
    const inboxes = {};
    const folderInfo = {};
    for (let i = 1; i <= 101; i += 1) {
      const id = `account${i}`;
      accounts.push({ id, name: id, identities: [{ email: `${id}@example.invalid` }] });
      inboxes[id] = inboxFolder(id);
      folderInfo[inboxes[id].id] = { unreadMessageCount: 0 };
    }
    const state = await collectMailState(makeMessenger({ accounts, inboxes, folderInfo }));
    assert.equal(state.accounts.length, 100);
    assert.equal(state.accounts.at(-1).id, "account100");
    assert.equal(Object.keys(state.unread_counts).length, 100);
  });

  it("a messenger error aborts collection without a partial state", async () => {
    for (const name of [
      "accounts.list",
      "folders.query",
      "folders.getFolderInfo",
      "messages.query",
      "messages.continueList",
    ]) {
      const scenario = standardScenario();
      scenario.fail = { [name]: new Error("test error") };
      await assert.rejects(collectMailState(makeMessenger(scenario)), /test error/, name);
    }
  });

  it("the largest possible state fits in a 1 MiB frame", async () => {
    const accounts = [];
    const inboxes = {};
    const folderInfo = {};
    const pages = {};
    const filler = "\u0001".repeat(300);
    for (let i = 1; i <= 100; i += 1) {
      const id = `account${String(i).padStart(3, "0")}`;
      const email = `${"e".repeat(320 - 16 - 3)}${String(i).padStart(3, "0")}@example.invalid`;
      accounts.push({ id, name: filler, identities: [{ email }] });
      inboxes[id] = inboxFolder(id);
      folderInfo[inboxes[id].id] = { unreadMessageCount: i === 1 ? 50 : 0 };
    }
    pages[inboxes.account001.id] = {
      id: null,
      messages: Array.from({ length: 50 }, (_, i) =>
        header(i + 1, {
          messageId: `${String(i).padStart(2, "0")}${"m".repeat(996)}`,
          author: filler,
          subject: filler,
          date: new Date(Date.UTC(2026, 9, 1, 0, i)),
        }),
      ),
    };
    const state = await collectMailState(makeMessenger({ accounts, inboxes, folderInfo, pages }));
    assert.equal(state.accounts.length, 100);
    assert.equal(state.accounts[0].email.length, 320);
    assert.equal(state.messages.length, 50);
    assert.equal(state.messages[0].message_id.length, 998);
    const bytes = Buffer.byteLength(JSON.stringify({ v: 1, type: "mail_state", ...state }));
    assert.ok(bytes < 1048576, `${bytes} B`);
  });
});
