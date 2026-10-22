// What every page component shares: `html` (htm bound to Preact) and the text helper.
import { h } from "preact";
import { render, TextsError } from "../lib/i18n.js";
import htm from "../vendor/htm.module.js";

export const html = htm.bind(h);

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

// `t(code, params)`: the catalog text (the code itself when it cannot be rendered);
// `t.or(code, fallback)`: the text, or `fallback` when the catalog has no such code.
export function translator(texts) {
  const t = (code, params = {}) => {
    try {
      return render(texts, code, params);
    } catch (exc) {
      if (exc instanceof TextsError) return code;
      throw exc;
    }
  };
  t.or = (code, fallback) => (own(texts, code) ? t(code) : fallback);
  t.texts = texts;
  return t;
}
