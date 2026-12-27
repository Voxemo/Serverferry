import { defineConfig, globalIgnores } from 'eslint/config'
import nextVitals from 'eslint-config-next/core-web-vitals'
import nextTypescript from 'eslint-config-next/typescript'

export default defineConfig([
  ...nextVitals,
  ...nextTypescript,
  {
    rules: {
      // What the browser draws by itself does not follow the theme.
      'no-alert': 'error',
      'no-restricted-syntax': [
        'error',
        {
          selector: 'JSXOpeningElement[name.type="JSXIdentifier"][name.name=/^[a-z]/] > JSXAttribute[name.name="title"]',
          message: 'Use {...tip(text)} from lib/tip: the browser draws a title in its own style.',
        },
        {
          selector: 'JSXAttribute[name.name="type"][value.value=/^(date|time|month|week|datetime-local|color)$/]',
          message: 'The browser draws this picker in its own style. Use a component such as DateInput.',
        },
      ],
    },
  },
  globalIgnores(['.next/**', 'out/**', 'next-env.d.ts']),
])
