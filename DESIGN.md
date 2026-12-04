# PharmaCore design system

What the frontend does today, so every person and agent builds screens that match. Source of truth is the code: `frontend/src/index.css` (tokens, dark mode, print) and `frontend/src/shared/`. Where the code is inconsistent, this file says so in "Known inconsistencies" instead of inventing a rule.

## Stack
Tailwind CSS v4 utility classes (no component library), React 19, `lucide-react` icons, `recharts` charts. Fonts are bundled with the app (no internet needed in a pharmacy).

## Colors
- **Brand accent: Clinical Teal** (default). Tokens `clinical-50..950` and `teal-*` in `@theme` (`index.css`). Primary button, focus ring, active nav, badges use `teal-600` and its shades. Focus outline is `#0f766e` (light) and `#2dd4bf` (dark).
- **Accent palettes** the user can switch in settings: `teal` (default), `emerald`, `sapphire`. They work by remapping the `teal-*` and `clinical-*` variables via `html[data-accent="..."]`. So always use `teal-*`/`clinical-*` for brand color, never a hard-coded hex, or the palette switch will not reach it.
- **Neutrals:** `slate-*` (about 2,200 uses). Text `slate-900/700/500`, borders `slate-200`, page `slate-50`, cards `white`. The sidebar is dark obsidian (`obsidian-900` `#0c1821`).
- **Status colors:** `emerald` ok/paid/in stock, `amber` warning/expiring, `rose` error/overdue/danger, `blue` info. Do not use color alone: pair with text or an icon.
- **Dark mode:** class `dark` on `<html>`, stored in `localStorage` key `pharmacore_theme`. It is implemented as remaps in `index.css` (`html.dark .bg-white`, `.text-slate-700`, ...). A color utility that is not remapped there stays light in dark mode, so when you introduce a new color utility, check the page in dark mode and add the remap.
- Contrast: keep text at WCAG AA (4.5:1). The accent palettes were chosen for that.

## Typography
- Arabic (`dir="rtl"`): **Cairo**. English: **Plus Jakarta Sans**. Each falls back to the other, then to system fonts. Weights bundled: 400-800.
- Use Tailwind sizes (`text-xs` to `text-2xl`); headings `font-bold`, labels `font-semibold`/`font-medium`. `tabular-nums` is used in 25 files (money and count columns); use it for any column of numbers.
- Format money, dates and numbers with the project's shared formatters (`formatEGP` in `shared/i18n/i18n.ts`; `formatDate`, `formatDateTime`, `formatHM`, `formatMonth` in `shared/i18n/dateFormat.ts`), never by hand, so digits and signs follow the language setting.

## Spacing and shape
- Spacing is Tailwind's 4 px scale. The common ones: `px-4 py-2` buttons and inputs, `px-3`, `p-4` cards, `gap-2` and `gap-3` rows.
- Corners: `rounded-xl` (most common: inputs, buttons, cards), `rounded-2xl` (panels, modals), `rounded-lg` (compact controls), `rounded-full` (badges, avatars), `rounded-3xl` (38 uses, large blocks).
- Shadows: `shadow-2xl` (dialogs, 38 uses), `shadow-sm` (cards, 12), `shadow-xl`, `shadow-md` (4 each). Cards are white with a `slate-200` border.

## RTL rules (the product is Arabic first)
- Language is a runtime setting. `<html dir>` flips between `rtl` and `ltr`.
- Use **logical** classes: `ms-*`, `me-*`, `ps-*`, `pe-*`, `text-start`, `text-end`, `start-*`, `end-*`. Do not use `ml-*`, `mr-*`, `pl-*`, `pr-*`, `text-left`, `text-right` (today the code uses none of them; keep it that way).
- Use `rtl:` only for things that must mirror by hand, such as a direction arrow (`rtl:rotate-180`).
- Content that must stay left-to-right inside an RTL page gets `dir="ltr"`: times (`09:00-17:00`), phone numbers, barcodes, SKUs, English-only codes. Charts stay LTR (`.recharts-wrapper { direction: ltr }`).
- Every visible string has Arabic and English through the i18n files; tests (`noInlineStrings`, `noRawLocale`) fail on hard-coded strings. Check the Arabic page in a real browser: alignment, digits, signs (a minus sign must not jump to the wrong side of a number).

## Icons
Only `lucide-react` (66 files). Stroke icons, sized `w-4 h-4` (157 uses, buttons and inline) or `w-5 h-5` (59 uses, headers). An icon-only button needs an `aria-label`. Product art and illustrations are SVG files under `docs/readme-assets` (README only).

## No emoji in the product UI
Owner rule: the UI is always professional, no emoji. Use a lucide icon or text. This applies to any new string in `frontend/src` and to the desktop windows.

## Components
Shared pieces live in `frontend/src/shared/ui`: `DialogBox`, `LoadError`, `OfflineBanner`, `Skeleton`, `MedImage`, `ContactsImportDialog`. Reuse them. Do not add a second dialog or loading pattern.

## Printing
Print rules are in `index.css` under `@media print`. A4 slips use class `a4-slip` (page `A4`, 12 mm margin). A page without a print area must not print blank (fixed in #701).

## Known inconsistencies (not fixed here, listed so nobody copies them)
1. Some text uses symbol characters that are close to emoji: `✕` (POSSplitPayments, POSPage), `★` (DesktopControlPanel), `⚠` (EmployeesPage), `🔒` (WhoIsOn, an actual emoji). Ten files in total. They break the no-emoji rule or at least render differently per font; replace with lucide icons (`X`, `Star`, `AlertTriangle`, `Lock`).
2. Dark mode is a list of remaps in `index.css`, not tokens. New colors are easy to miss. Moving to semantic tokens would remove the whole class of bug but is a large change.
3. Brand color is applied through `teal-*` names even when the accent is emerald or sapphire, so the name `teal` no longer says the color. Harmless, but confusing.
4. Radius and padding vary (`rounded-xl` and `rounded-2xl` are both common for cards). There is no written card standard in the code; pick `rounded-2xl` for panels and `rounded-xl` for controls going forward.
5. Spacing values like `py-2.5` and `py-1.5` appear next to `py-2` and `py-3` for similar controls.

## Theme color question
The code ships Clinical Teal as default with `emerald` and `sapphire` as user-selectable accents. Changing the default brand color is a one-line change in `index.css` plus checking contrast; it is an owner choice, so do not change it inside an unrelated PR.

## Before you open a UI PR
Look at it in Arabic and English, in light and dark mode, at a narrow and a wide window. Attach a screenshot of the Arabic view.
