// Pure timing helpers for the caption overlay. No Remotion imports, so tests can run them directly.

export type TimedCaption = { start: number };

export type CaptionWord = TimedCaption & { text: string; end: number };
export type CaptionPage = { words: CaptionWord[]; start: number; end: number };

const MAX_PAGE_CHARACTERS = 26;
const PAGE_BREAK_GAP_SEC = 0.45;
const PAGE_TAIL_SEC = 0.15;
const PHRASE_END = /[.!?…。？！,;:][\)\]"'’”»]*$/u;

export const buildCaptionPages = (
  words: CaptionWord[],
  wordsPerPage: number,
): CaptionPage[] => {
  const limit = Number.isFinite(wordsPerPage) ? Math.max(1, Math.floor(wordsPerPage)) : 3;
  const pages: CaptionPage[] = [];
  let page: CaptionPage | undefined;
  let characters = 0;
  for (const word of words) {
    const wordCharacters = [...word.text].length;
    const previous = page?.words[page.words.length - 1];
    if (
      !page ||
      page.words.length >= limit ||
      word.start - page.end >= PAGE_BREAK_GAP_SEC ||
      characters + 1 + wordCharacters > MAX_PAGE_CHARACTERS ||
      (previous !== undefined && PHRASE_END.test(previous.text))
    ) {
      if (page) {
        // The next page takes over at its first word even if the earlier word still overlaps.
        page.end = Math.min(page.end + PAGE_TAIL_SEC, word.start);
      }
      page = { words: [], start: word.start, end: word.end };
      pages.push(page);
      characters = 0;
    }
    characters += (page.words.length === 0 ? 0 : 1) + wordCharacters;
    page.words.push(word);
    page.end = Math.max(page.end, word.end);
  }
  if (page) {
    page.end += PAGE_TAIL_SEC;
  }
  return pages;
};

export const captionPageAt = (pages: CaptionPage[], t: number): CaptionPage | undefined => {
  let lower = 0;
  let upper = pages.length;
  while (lower < upper) {
    const middle = Math.floor((lower + upper) / 2);
    if (pages[middle].start <= t) {
      lower = middle + 1;
    } else {
      upper = middle;
    }
  }
  const page = pages[lower - 1];
  return page && t < page.end ? page : undefined;
};

// Index of the word to highlight at time t: the last word that has started. Between words (or
// after the page's last word) the most recently spoken word stays highlighted, instead of the
// first word of the page, which is what a plain findIndex fallback to 0 would show.
export const activeWordIndex = (page: TimedCaption[], t: number): number => {
  let idx = 0;
  for (let i = 0; i < page.length; i++) {
    if (t >= page[i].start) {
      idx = i;
    }
  }
  return idx;
};
