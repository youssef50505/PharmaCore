/**
 * The shape of the bilingual sentence tables, in a module with no values in it.
 *
 * `api.ts` reads the tables through a dynamic import so they are not in the first load (see `sentenceTables()` there);
 * this type file keeps the import graph free of a static dependency on the tables themselves, so a type import cannot
 * pull them back into the shared chunk.
 */
export type Sentence = { ar: string; en: string };
/** The inventory and delivery tables hold a pair, `say(...DELIVERY_ERRORS[code])` spreads it. */
export type SentencePair = [string, string];

export type SentenceTables = {
  ERROR_MESSAGES: Record<string, Sentence>;
  INVENTORY_ERRORS: Record<string, SentencePair>;
  DELIVERY_ERRORS: Record<string, SentencePair>;
};
