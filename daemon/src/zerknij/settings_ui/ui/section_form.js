// A module's form: its config section from `describeSection`, then its secrets (write-only),
// with the validation errors next to their fields.
import { useMemo } from "preact/hooks";
import { getAt, setAt, unsetAt } from "../lib/draft.js";
import { errorText, joinPath, mapErrors } from "../lib/errors.js";
import { describeSection } from "../lib/form_model.js";
import { FormFields, SecretFields } from "./fields.js";
import { html } from "./html.js";

const NO_PATHS = new Set();
// A path below its section: `[<id>, ...]` or `["secrets", <id>, ...]`.
const sectionPath = (path) => path.slice(path[0] === "secrets" ? 2 : 1);

// Errors with no field of their own (the section itself, an unknown key), with their path below
// the page's root (`relative`).
export function SectionErrors({ errors, t, relative = (path) => path }) {
  if (errors.length === 0) return null;
  return html`<ul class="errors section-errors">
    ${errors.map((error) => {
      const where = joinPath(relative(error.path));
      const text = errorText(t.texts, error);
      return html`<li>${where ? `${where}: ${text}` : text}</li>`;
    })}
  </ul>`;
}

export function SectionForm({ section, files, draft, secretChanges, errors, t, edit, setSecret }) {
  const id = section.id;
  const secrets = files.secrets[id] ?? null;
  const node = useMemo(() => describeSection(section.schema, { keyPrefix: id }), [section]);
  const secretsNode = useMemo(
    () =>
      section.secrets_schema
        ? describeSection(section.secrets_schema, {
            secretFields: secrets?.secret_fields ?? section.secret_fields,
            keyPrefix: id,
          })
        : null,
    [section, secrets],
  );
  const mapped = mapErrors(errors, { id, config: node, secrets: secretsNode });
  const ctx = {
    t,
    errors: mapped.byField,
    idPrefix: id,
    readonly: NO_PATHS,
    set: (at, value) => edit((config) => setAt(config, [id, ...at], value)),
    unset: (at) => edit((config) => unsetAt(config, [id, ...at])),
  };
  const sctx = {
    ...ctx,
    idPrefix: `${id}-secrets`,
    errors: mapped.bySecretField,
    values: secrets?.values ?? {},
    changes: secretChanges[id] ?? {},
    change: (path, change) => setSecret(id, path, change),
  };
  return html`<form class="section-form" novalidate onSubmit=${(event) => event.preventDefault()}>
    <${SectionErrors} errors=${mapped.section} t=${t} relative=${sectionPath} />
    <${FormFields} node=${node} value=${getAt(draft, [id])} ctx=${ctx} />
    ${secretsNode
      ? html`<fieldset class="group secrets">
          <legend>${t("panel.secrets")}</legend>
          <${SecretFields} node=${secretsNode} sctx=${sctx} />
        </fieldset>`
      : null}
  </form>`;
}
