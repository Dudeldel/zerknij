// Collecting the full mail state for the daemon (spec §7.6): accounts, unread counters
// in the Inbox and up to 50 newest unread messages. `messenger` is injected.
//
// The limits are the same as in the daemon (`zerknij.modules.mail.hub`; enforced by
// `tests/modules/mail/test_thunderbird_contract.py`): an item that would violate them is skipped or
// truncated here, because the daemon rejects the whole invalid state.

export const MAX_ACCOUNTS = 100;
export const MAX_MESSAGES = 50;
export const MAX_TEXT_CHARS = 300;
export const MAX_MESSAGE_ID_CHARS = 998;
export const MAX_EMAIL_CHARS = 320;
export const ACCOUNT_ID_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/;
export const MIN_DATE_YEAR = 1;
export const MAX_DATE_YEAR = 9998;

/** String truncated to `max` code points (does not split surrogate pairs); a non-string gives "". */
export function truncateText(text, max = MAX_TEXT_CHARS) {
  if (typeof text !== "string") return "";
  const points = Array.from(text);
  return points.length <= max ? text : points.slice(0, max).join("");
}

/** The inbox folder: `specialUse` is an array containing "inbox". */
export function isInbox(folder) {
  return Array.isArray(folder?.specialUse) && folder.specialUse.includes("inbox");
}

// Length in code points, like `len` in Python on the daemon side.
function codePoints(text) {
  return Array.from(text).length;
}

function accountEmail(account) {
  const email = account.identities?.[0]?.email;
  return typeof email === "string" ? email.trim() : "";
}

function unreadCount(info) {
  const count = info?.unreadMessageCount;
  return Number.isInteger(count) && count >= 0 ? count : 0;
}

// Message-ID header without one surrounding `<>` pair (§7.6); `null` when unusable.
function messageId(header) {
  const raw = header.headerMessageId;
  if (typeof raw !== "string") return null;
  const id = raw.length >= 2 && raw.startsWith("<") && raw.endsWith(">") ? raw.slice(1, -1) : raw;
  if (id === "" || codePoints(id) > MAX_MESSAGE_ID_CHARS) return null;
  return id;
}

// Date as ISO 8601 (UTC); `null` for an invalid one or one outside the years the daemon accepts.
function messageDate(header) {
  const date = header.date;
  if (!(date instanceof Date) || Number.isNaN(date.getTime())) return null;
  const year = date.getUTCFullYear();
  if (year < MIN_DATE_YEAR || year > MAX_DATE_YEAR) return null;
  return date.toISOString();
}

async function unreadHeaders(messenger, folderId) {
  const headers = [];
  let page = await messenger.messages.query({ folderId, unread: true });
  headers.push(...(page.messages ?? []));
  while (page.id) {
    page = await messenger.messages.continueList(page.id);
    headers.push(...(page.messages ?? []));
  }
  return headers;
}

function compareMessages(a, b) {
  if (a.date !== b.date) return a.date < b.date ? 1 : -1; // ISO in UTC: string order = time order
  if (a.account_id !== b.account_id) return a.account_id < b.account_id ? -1 : 1;
  if (a.message_id !== b.message_id) return a.message_id < b.message_id ? -1 : 1;
  return 0;
}

/**
 * Full state `{accounts, unread_counts, messages}`. An error in any `messenger.*` call
 * rejects the promise (no partial state).
 */
export async function collectMailState(messenger) {
  const accounts = [];
  const unreadCounts = {};
  const messages = [];

  for (const account of await messenger.accounts.list(false)) {
    if (accounts.length >= MAX_ACCOUNTS) break;
    const email = accountEmail(account);
    if (email === "" || codePoints(email) > MAX_EMAIL_CHARS) continue;
    if (typeof account.id !== "string" || !ACCOUNT_ID_PATTERN.test(account.id)) continue;

    const [inbox] = await messenger.folders.query({
      accountId: account.id,
      specialUse: ["inbox"],
    });
    if (!inbox) continue;
    const unread = unreadCount(await messenger.folders.getFolderInfo(inbox.id));

    accounts.push({ id: account.id, name: truncateText(account.name ?? ""), email });
    unreadCounts[account.id] = unread;
    // `messages.query` walks the whole folder, so we do not call it when nothing is unread.
    if (unread === 0) continue;

    for (const header of await unreadHeaders(messenger, inbox.id)) {
      const id = messageId(header);
      const date = messageDate(header);
      // A `tb_id` that is not an integer ≥ 1 would break the whole state in the daemon.
      if (id === null || date === null || !Number.isInteger(header.id) || header.id < 1) continue;
      messages.push({
        tb_id: header.id,
        message_id: id,
        account_id: account.id,
        from: truncateText(header.author ?? ""),
        subject: truncateText(header.subject ?? ""),
        date,
      });
    }
  }

  messages.sort(compareMessages);
  return { accounts, unread_counts: unreadCounts, messages: messages.slice(0, MAX_MESSAGES) };
}
