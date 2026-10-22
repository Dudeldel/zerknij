// Status cards: a module's (whether it runs, or why not, and its checks; on the module page the
// reason is shown only here) and the core's (the core lines). Each shows the time of the last
// check, "Sprawdź teraz" and, for an owner with a wizard, its button (active from the wizard
// engine on).
//
// `status` is the panel's `{report, checking, problem}`: the last report (null before the first
// run), whether a check is running, and a text when the last request failed.
import { coreCard, localTime, moduleCard, moduleState } from "../lib/status.js";
import { html } from "./html.js";

function CheckRows({ rows, t }) {
  if (rows.length === 0) return null;
  return html`<ul class="checks">
    ${rows.map(
      (row) => html`<li class=${row.ok ? "check-row ok" : "check-row failed"}>
        <span class="mark" aria-hidden="true">${row.ok ? "✔" : "✘"}</span>
        <span>
          ${t(row.name.code, row.name.params)}: ${t(row.detail.code, row.detail.params)}
          ${row.hint ? html` <span class="hint">${t(row.hint.code, row.hint.params)}</span>` : null}
        </span>
      </li>`,
    )}
  </ul>`;
}

function Card({ status, state, rows, setup, t, onCheck }) {
  const report = status.report;
  return html`<div class="status-card" aria-busy=${status.checking ? "true" : null}>
    ${state === null ? null : html`<p class="status-state">${state}</p>`}
    <${CheckRows} rows=${rows} t=${t} />
    <div class="status-foot">
      <span class="status-time">
        ${report
          ? t("panel.checked_at", { time: localTime(report.checked_at) })
          : t("panel.never_checked")}
      </span>
      <button type="button" disabled=${status.checking} onClick=${() => onCheck()}>
        ${t("panel.check_now")}
      </button>
      ${setup === null ? null : html`<button type="button" disabled>${t("panel.wizard")}</button>`}
    </div>
    ${status.problem ? html`<p class="errors" role="alert">${status.problem}</p>` : null}
  </div>`;
}

export function ModuleStatusCard({ section, status, t, onCheck }) {
  const card = moduleCard(status.report, section.id);
  const { enabled, reason } = moduleState(status.report, section);
  let state = t("panel.enabled");
  if (!enabled) state = reason ? t(reason.code, reason.params) : t("panel.disabled");
  return html`<${Card}
    status=${status}
    state=${state}
    rows=${card?.rows ?? []}
    setup=${section.setup}
    t=${t}
    onCheck=${onCheck}
  />`;
}

export function CoreStatusCard({ schema, status, t, onCheck }) {
  const card = coreCard(status.report);
  return html`<${Card}
    status=${status}
    state=${null}
    rows=${card?.rows ?? []}
    setup=${schema.core.setup}
    t=${t}
    onCheck=${onCheck}
  />`;
}
