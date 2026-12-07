import type { Config } from "./config.ts";
import { overrideFor, place, type Override } from "./render.ts";
import type { Store } from "./store.ts";
import type { Entry } from "./taxonomy.ts";

export type Card = { id: string; name: string; source: string; description: string; path: string; moments: string[]; invoke?: string };

/** One card per visible skill, its moments ordered by fit. `slashable` says whether Claude Code loads an npx skill under its own name. */
export function catalogue(store: Store, entries: Entry[], r: Config["render"], overrides: Record<string, Override>, slashable: (name: string) => boolean): Card[] {
  const cards: Card[] = [];
  for (const [id, v] of Object.entries(store.skills)) {
    const o = overrideFor(overrides, id, v);
    if (o?.hide) continue;
    const moments = place(id, v, entries, r, o)
      .sort((a, b) => b.p - a.p)
      .map((p) => p.id);
    cards.push({ id, name: v.name, source: v.source, description: v.description, path: v.path, moments, invoke: invocation(v.source, v.name, slashable) });
  }
  return cards.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

function invocation(source: string, name: string, slashable: (name: string) => boolean): string | undefined {
  if (source === "claude") return `/${name}`;
  if (source.startsWith("plugin:")) return `/${source.slice("plugin:".length)}:${name}`;
  if (source === "npx" && slashable(name)) return `/${name}`;
  return undefined;
}

/** How many of a skill's moments, best fit first, count toward the text that both searches read. */
export const MOMENTS_SEARCHED = 2;
/** BM25 constants: K1 caps how much repeating a word adds, B how much a long text is marked down. */
const K1 = 1.2;
const B = 0.75;

const terms = (s: string) => s.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 1);

/**
 * BM25 over each skill's name (counted three times), description and the "when" lines of its best-fitting
 * moments. A query word matches every word it starts, so "test" finds "tests" but not "latest", and is weighed by
 * how few skills it matches: "flaky" counts for a lot, "to" (in "to", "tools", "tokens") for almost nothing.
 */
function keyword(cards: Card[], query: string, entries: Entry[]): { words: string[]; by: Map<string, number> } {
  const words = [...new Set(terms(query))];
  const by = new Map<string, number>();
  if (!words.length) return { words, by };
  const when = new Map(entries.map((e) => [e.id, e.when]));
  const docs = cards.map((c) => {
    const ws = terms([c.name, c.name, c.name, c.description, ...c.moments.slice(0, MOMENTS_SEARCHED).map((m) => when.get(m) ?? m)].join(" "));
    const tf = new Map<string, number>();
    for (const w of ws) tf.set(w, (tf.get(w) ?? 0) + 1);
    return { tf, len: ws.length };
  });
  const vocab = [...new Set(docs.flatMap((d) => [...d.tf.keys()]))];
  const avg = docs.reduce((n, d) => n + d.len, 0) / docs.length;
  for (const q of words) {
    const forms = vocab.filter((w) => w.startsWith(q));
    const tfs = docs.map((d) => forms.reduce((n, w) => n + (d.tf.get(w) ?? 0), 0));
    const df = tfs.filter(Boolean).length;
    const idf = Math.log(1 + (docs.length - df + 0.5) / (df + 0.5));
    tfs.forEach((f, i) => {
      if (f) by.set(cards[i].id, (by.get(cards[i].id) ?? 0) + (idf * f * (K1 + 1)) / (f + K1 * (1 - B + (B * docs[i].len) / avg)));
    });
  }
  return { words, by };
}

/** Keyword matches only, best BM25 score first. */
export function search(cards: Card[], query: string, entries: Entry[]): Card[] {
  const { words, by } = keyword(cards, query, entries);
  if (!words.length) return cards;
  return cards.filter((c) => by.has(c.id)).sort((a, b) => by.get(b.id)! - by.get(a.id)! || a.name.localeCompare(b.name));
}

/** Reciprocal-rank constant: higher flattens the gap between first and tenth place in each list. */
export const RRF_K = 60;

/**
 * Ranks by meaning and keywords together when similarities are given: each skill scores 1/(RRF_K + rank) in
 * the meaning order, plus the same for its rank among keyword matches. A skill near the top of both lists
 * wins, and either list alone can still lift a skill the other misses. Without similarities it is the keyword search.
 */
export function rank(cards: Card[], query: string, entries: Entry[], sims?: Map<string, number>): Card[] {
  if (!sims?.size) return search(cards, query, entries);
  if (!terms(query).length) return cards;
  const score = new Map<string, number>();
  const add = (list: Card[]) => list.forEach((c, i) => score.set(c.id, (score.get(c.id) ?? 0) + 1 / (RRF_K + i + 1)));
  add([...cards].sort((a, b) => (sims.get(b.id) ?? -1) - (sims.get(a.id) ?? -1)));
  add(search(cards, query, entries));
  return [...cards].sort((a, b) => score.get(b.id)! - score.get(a.id)! || a.name.localeCompare(b.name));
}

export function plain(cards: Card[], limit: number): string {
  const blocks = cards.slice(0, limit).map((c) =>
    [
      `name: ${c.name}`,
      ...(c.invoke ? [`invoke: ${c.invoke}`] : []),
      `moments: ${c.moments.join(", ") || "none"}`,
      `description: ${c.description}`,
      `path: ${c.path}`,
    ].join("\n"),
  );
  const more = cards.length - limit;
  return blocks.join("\n\n") + (more > 0 ? `\n\n${more} more. Add words to narrow, or pass --limit ${cards.length}.` : "") + "\n";
}

/** The picker opens only for a person at a terminal: both ends are TTYs, fzf exists, and no output format was asked for. */
export function shouldPick(o: { json?: boolean; plain?: boolean; stdinTTY: boolean; stdoutTTY: boolean; fzf: boolean }): boolean {
  return !o.json && !o.plain && o.stdinTTY && o.stdoutTTY && o.fzf;
}
