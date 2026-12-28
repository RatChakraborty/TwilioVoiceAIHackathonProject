import { useState } from "react";
import { cents, type Issue } from "./api";

export type Values = Record<string, Record<string, number>>;

/** Reads the fields below. Throws an Error with a message for the person if an amount is wrong. */
export function readValues(form: FormData, issues: Issue[]): Values {
  const values: Values = {};
  for (const issue of issues) {
    const favourite = String(form.get(issue.id) ?? "any");
    const gap = String(form.get(`gap-${issue.id}`) ?? "").trim();
    const worth = gap ? cents(gap) : 0;
    if (worth === null) throw new Error(`Enter a dollar amount for ${issue.label.toLowerCase()}.`);
    const strict = form.get(`only-${issue.id}`) === "on";
    values[issue.id] = {};
    for (const option of issue.options) {
      const wanted = favourite === "any" || favourite === option.id;
      if (wanted) values[issue.id][option.id] = favourite === "any" ? 0 : worth;
      else if (!strict) values[issue.id][option.id] = 0;
    }
  }
  return values;
}

export function Preferences({ issues }: { issues: Issue[] }) {
  const [choice, setChoice] = useState<Record<string, string>>({});
  return issues.map((issue) => {
    const picked = choice[issue.id] ?? "any";
    return (
      <fieldset key={issue.id}>
        <legend>{issue.label}</legend>
        <div className="choices">
          {[{ id: "any", label: "Either is fine" }, ...issue.options].map((option) => (
            <label key={option.id}>
              <input
                type="radio"
                name={issue.id}
                value={option.id}
                checked={picked === option.id}
                onChange={() => setChoice({ ...choice, [issue.id]: option.id })}
              />
              <span className="cap">{option.label}</span>
            </label>
          ))}
        </div>
        {picked !== "any" && (
          <div className="pair">
            <label className="field">
              <span>What that's worth to you, in dollars</span>
              <input name={`gap-${issue.id}`} inputMode="decimal" placeholder="20" />
            </label>
            <label className="check">
              <input type="checkbox" name={`only-${issue.id}`} /> I won't accept anything else
            </label>
          </div>
        )}
      </fieldset>
    );
  });
}

export function StyleField() {
  return (
    <label className="field">
      <span>How should your agent haggle?</span>
      <select name="style" defaultValue="charming">
        <option value="friendly">Friendly, settles sooner</option>
        <option value="charming">Charming, takes its time</option>
        <option value="tough">Tough, gives up little</option>
      </select>
    </label>
  );
}
