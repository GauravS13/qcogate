/** "WAITING_FOR_LLM" -> "Waiting for LLM". Turns any raw enum or event type into a sentence-case label. */
export function humanize(raw: string | null | undefined): string {
  if (!raw) return "";
  const s = raw.replaceAll("_", " ").toLowerCase().replace(/\bllm\b/g, "LLM").replace(/\bqco\b/g, "QCO");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Real pluralisation: plural(1, "run") -> "1 run", plural(2, "run") -> "2 runs". */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Lower-case the first letter for mid-sentence use, without touching acronyms such as LLM. */
export const lcFirst = (s: string): string => s.charAt(0).toLowerCase() + s.slice(1);
