/**
 * A hover text in the colours of the theme, shown by components/ui/tooltips.tsx. Never use the `title` attribute of an
 * HTML element for this: the browser draws that in its own style. The linter refuses it.
 */
export const tip = (text: string | null | undefined | false) =>
  text ? { 'data-tip': text, 'aria-description': text } : {}
