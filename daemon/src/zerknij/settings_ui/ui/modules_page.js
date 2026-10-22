// The module list (registry order: name, switch, state) and a module's page (its switch, status
// card and form, or the macros module's own editor). The switch edits the draft by
// `toggleModule`'s rules; the normal save applies it.
import { moduleIsOn } from "../lib/draft.js";
import { routeHash } from "../lib/routes.js";
import { html } from "./html.js";
import { MacrosPage } from "./macros_page.js";
import { SectionForm } from "./section_form.js";
import { ModuleStatusCard } from "./status_card.js";

// Why a module does not run now (the loader's reason in the running daemon), or nothing.
function ModuleState({ section, t }) {
  if (section.runs) return null;
  const text = section.reason ? t(section.reason.code, section.reason.params) : t("panel.disabled");
  return html`<span class="state" id=${`state-${section.id}`}>${text}</span>`;
}

function ModuleSwitch({ section, draft, t, onToggle }) {
  const on = moduleIsOn(draft, section.id, section.default_enabled);
  const id = `switch-${section.id}`;
  return html`<label class="switch">
    <input
      type="checkbox"
      role="switch"
      id=${id}
      checked=${on}
      aria-labelledby=${`name-${section.id} ${id}-text`}
      onChange=${(event) => {
        const input = event.currentTarget;
        onToggle(section, input.checked);
        input.checked = on; // the draft decides; the next render puts the new position
      }}
    />
    <span id=${`${id}-text`}>${t(on ? "panel.enabled" : "panel.disabled")}</span>
  </label>`;
}

export function ModulesPage({ schema, draft, t, onToggle }) {
  return html`<section>
    <h2>${t("panel.modules")}</h2>
    <ul class="modules">
      ${schema.sections.map(
        (section) => html`<li key=${section.id} class="module-row">
          <a href=${routeHash({ page: "module", id: section.id })} id=${`name-${section.id}`}>
            ${section.name}
          </a>
          <${ModuleSwitch} section=${section} draft=${draft} t=${t} onToggle=${onToggle} />
          <${ModuleState} section=${section} t=${t} />
        </li>`,
      )}
    </ul>
  </section>`;
}

export function ModulePage(props) {
  const { section, draft, t, onToggle, status, onCheck, onWizard } = props;
  // The macros have their own link in the header; any other module's page leads back to the list.
  return html`<section>
    ${section.id === "macros"
      ? null
      : html`<a class="back" href=${routeHash({ page: "modules" })}>← ${t("panel.modules")}</a>`}
    <h2 id=${`name-${section.id}`}>${section.name}</h2>
    <div class="module-head">
      <${ModuleSwitch} section=${section} draft=${draft} t=${t} onToggle=${onToggle} />
    </div>
    <${ModuleStatusCard}
      section=${section}
      status=${status}
      t=${t}
      onCheck=${onCheck}
      onWizard=${onWizard}
    />
    ${section.editor === "form" ? html`<${SectionForm} ...${props} />` : null}
    ${section.editor === "macros" ? html`<${MacrosPage} ...${props} />` : null}
  </section>`;
}
