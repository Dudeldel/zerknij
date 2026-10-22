// The core keys (`api`, `privacy`, `logging`, `ui`, `display_usb`) in the generic form;
// `api.listen` and `api.allow_lan` are shown read-only. Above the form, the core lines' status.
import { useMemo } from "preact/hooks";
import { setAt, unsetAt } from "../lib/draft.js";
import { mapErrors } from "../lib/errors.js";
import { describeSection } from "../lib/form_model.js";
import { FormFields } from "./fields.js";
import { html } from "./html.js";
import { SectionErrors } from "./section_form.js";
import { CoreStatusCard } from "./status_card.js";

export function CorePage({ schema, draft, errors, t, edit, status, onCheck, onWizard }) {
  const node = useMemo(() => describeSection(schema.core.schema, { keyPrefix: "core" }), [schema]);
  const readonly = useMemo(() => new Set(schema.core.readonly), [schema]);
  const mapped = mapErrors(errors, { id: null, config: node, secrets: null });
  const ctx = {
    t,
    errors: mapped.byField,
    idPrefix: "core",
    readonly,
    set: (at, value) => edit((config) => setAt(config, at, value)),
    unset: (at) => edit((config) => unsetAt(config, at)),
  };
  return html`<section>
    <h2>${t("panel.core")}</h2>
    <${CoreStatusCard}
      schema=${schema}
      status=${status}
      t=${t}
      onCheck=${onCheck}
      onWizard=${onWizard}
    />
    <form class="section-form" novalidate onSubmit=${(event) => event.preventDefault()}>
      <${SectionErrors} errors=${mapped.section} t=${t} />
      <${FormFields} node=${node} value=${draft} ctx=${ctx} />
    </form>
  </section>`;
}
