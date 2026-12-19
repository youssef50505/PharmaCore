/**
 * Whether the register has to go compact (#2535). Measured, not a round number: at 1440x900 the full layout fits
 * (520px of room for 483px of content) and stays exactly as approved; at 1366 the chrome above the scroll area costs
 * 42px more because the shortcut row wraps, so 1366x900 misses by about 5px too.
 *
 * It takes the room the page really has, so the app's zoom (#2693) counts: a 1366x768 window at 150% has 911x512 CSS
 * pixels, and that is a compact register even though the window is 1366 wide.
 */
export const COMPACT_MAX_HEIGHT = 899;
export const COMPACT_NARROW_MAX_WIDTH = 1399;
export const COMPACT_NARROW_MAX_HEIGHT = 949;

export const isCompactViewport = (width: number, height: number): boolean =>
  height <= COMPACT_MAX_HEIGHT || (width <= COMPACT_NARROW_MAX_WIDTH && height <= COMPACT_NARROW_MAX_HEIGHT);
