// The status report (`/api/v1/settings/status`) as the status cards show it. No DOM.
//
// A report is `{checked_at, core: [check], modules: {id: {enabled, reason, checks: [check]}}}`;
// a check is `{name, name_params, ok, code, params, hint_code, hint_params}`, every text a
// catalog code with its parameters.

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// A check as a row: its mark, and its name, detail and hint as `{code, params}` (no hint: null).
export function checkRow(check) {
  return {
    ok: check.ok === true,
    name: { code: check.name, params: check.name_params ?? {} },
    detail: { code: check.code, params: check.params ?? {} },
    hint:
      typeof check.hint_code === "string"
        ? { code: check.hint_code, params: check.hint_params ?? {} }
        : null,
  };
}

// The report, or null before the first run (`{checked_at: null}`) or for anything else.
export function parseReport(body) {
  if (!isPlain(body) || typeof body.checked_at !== "string") return null;
  if (!Array.isArray(body.core) || !isPlain(body.modules)) return null;
  return body;
}

// A module's card: whether it runs (or the loader's reason why not) and its rows; null when the
// report has no such module.
export function moduleCard(report, id) {
  if (report === null || !Object.hasOwn(report.modules, id)) return null;
  const entry = report.modules[id];
  if (!isPlain(entry)) return null;
  return {
    enabled: entry.enabled === true,
    reason: isPlain(entry.reason) ? entry.reason : null,
    rows: (Array.isArray(entry.checks) ? entry.checks : []).map(checkRow),
  };
}

// Whether a module runs, and the loader's reason when it does not: from the report when it has
// the module, else from the schema (the same running daemon, known before the first check).
export function moduleState(report, section) {
  const card = moduleCard(report, section.id);
  if (card !== null) return { enabled: card.enabled, reason: card.reason };
  return { enabled: section.runs === true, reason: isPlain(section.reason) ? section.reason : null };
}

export function coreCard(report) {
  return report === null ? null : { rows: report.core.map(checkRow) };
}

const two = (number) => String(number).padStart(2, "0");

// `checked_at` in the browser's local time, `YYYY-MM-DD HH:MM:SS` (as given when not a time).
export function localTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const day = `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
  return `${day} ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`;
}
