// Zbieranie pełnego stanu poczty dla daemona (spec §7.6): konta, liczniki nieprzeczytanych
// w Odebranych i do 50 najnowszych nieprzeczytanych. `messenger` jest wstrzykiwany.
//
// Limity są takie same jak w daemonie (`deskstation.hubs.mail`; pilnuje ich
// `tests/test_thunderbird_contract.py`): pozycja, która by ich nie spełniła, jest pomijana albo
// ucinana tutaj, bo daemon odrzuca cały niepoprawny stan.

export const MAX_ACCOUNTS = 100;
export const MAX_MESSAGES = 50;
export const MAX_TEXT_CHARS = 300;
export const MAX_MESSAGE_ID_CHARS = 998;
export const MAX_EMAIL_CHARS = 320;
export const ACCOUNT_ID_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/;
export const MIN_DATE_YEAR = 1;
export const MAX_DATE_YEAR = 9998;

/** Napis ucięty do `max` punktów kodowych (nie rozcina par surogatów); nie-napis daje "". */
export function truncateText(text, max = MAX_TEXT_CHARS) {
  if (typeof text !== "string") return "";
  const points = Array.from(text);
  return points.length <= max ? text : points.slice(0, max).join("");
}

/** Folder odebranych: `specialUse` jest tablicą zawierającą "inbox". */
export function isInbox(folder) {
  return Array.isArray(folder?.specialUse) && folder.specialUse.includes("inbox");
}

// Długość w punktach kodowych, jak `len` w Pythonie po stronie daemona.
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

// Nagłówek Message-ID bez jednej otaczającej pary `<>` (§7.6); `null`, gdy nie do użycia.
function messageId(header) {
  const raw = header.headerMessageId;
  if (typeof raw !== "string") return null;
  const id = raw.length >= 2 && raw.startsWith("<") && raw.endsWith(">") ? raw.slice(1, -1) : raw;
  if (id === "" || codePoints(id) > MAX_MESSAGE_ID_CHARS) return null;
  return id;
}

// Data jako ISO 8601 (UTC); `null` dla niepoprawnej i spoza lat, które przyjmuje daemon.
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
  if (a.date !== b.date) return a.date < b.date ? 1 : -1; // ISO w UTC: porządek napisów = czasu
  if (a.account_id !== b.account_id) return a.account_id < b.account_id ? -1 : 1;
  if (a.message_id !== b.message_id) return a.message_id < b.message_id ? -1 : 1;
  return 0;
}

/**
 * Pełny stan `{accounts, unread_counts, messages}`. Błąd któregokolwiek wywołania `messenger.*`
 * odrzuca obietnicę (bez częściowego stanu).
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
    // `messages.query` przechodzi cały folder, więc bez nieprzeczytanych go nie wołamy.
    if (unread === 0) continue;

    for (const header of await unreadHeaders(messenger, inbox.id)) {
      const id = messageId(header);
      const date = messageDate(header);
      // `tb_id` niebędący liczbą całkowitą ≥ 1 wywróciłby cały stan w daemonie.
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
