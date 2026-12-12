/**
 * What the counter reads when the server cannot take a sale at all.
 *
 * The shell already knows the difference between "the server is up on another version" (versionGate.ts), "the server
 * answers but its database is gone" and "nothing answers on that address". Only the first one used to reach the
 * cashier's screen; the other two left `noteAr` empty, so the page had nothing to show and the cashier found out at
 * the end of the cart, with the customer already at the counter. These are the two sentences for those states.
 *
 * They say three things, in this order, because that is the order the cashier needs them: what is broken, that a sale
 * cannot be recorded right now, and that the basket on the screen is not lost. They do not tell the cashier to retry -
 * a retry against a server that is down is the loop that gets a customer charged twice on paper.
 */

export function serverOfflineMessage(): { ar: string; en: string } {
  return {
    ar: 'السيرفر مش متاح دلوقتي (الجهاز مقفول أو الشبكة مقطوعة). مفيش بيع ولا مرتجع لحد ما يرجع — السلة اللي على الشاشة محفوظة، ومتحصّلش فلوس من عميل قبل ما يرجع.',
    en: 'The server is unreachable (the server PC is off or the link is down). No sale or return can be recorded until it is back; the cart on this screen is kept. Do not take money from a customer before it returns.',
  };
}

export function serverDegradedMessage(): { ar: string; en: string } {
  return {
    ar: 'السيرفر شغال بس قاعدة بياناته مش متاحة. مفيش بيع ولا مرتجع لحد ما ترجع — السلة اللي على الشاشة محفوظة.',
    en: 'The server is up but its database is not answering. No sale or return can be recorded until it is back; the cart on this screen is kept.',
  };
}
