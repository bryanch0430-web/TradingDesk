import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const CSS_PATH = new URL('../src/index.css', import.meta.url)

const LIGHT_SPEC = {
  bg: '#f6f5fa',
  surface: '#ffffff',
  'surface-2': '#f0eef7',
  'row-hover': '#f4f2fa',
  'row-sel': '#f1eefc',
  border: '#e5e2ee',
  'border-strong': '#d2cde0',
  grid: '#ece9f4',
  text: '#1e1b2c',
  'text-strong': '#0f0d18',
  'text-dim': '#5b566e',
  'text-faint': '#6c6681',
  head: '#5b566e',
  accent: '#5643b8',
  'accent-soft': '#f1eefc',
  'accent-line': '#b4a6f0',
  focus: '#6a55cc',
  primary: '#1e1b2c',
  'primary-text': '#ffffff',
  up: '#0f7a52',
  'up-soft': '#e2f2ea',
  down: '#c23a2b',
  'down-soft': '#fbe8e5',
  warn: '#8f5600',
  'warn-soft': '#fcefd9',
  ok: '#0f7a52',
  bad: '#c23a2b',
  'ma-fast': '#5b566e',
  'ma-slow': '#948eaa',
  'mk-news': '#7a748f',
  'mk-ai': '#1e1b2c',
  'mk-order': '#4a4560',
  'mk-setup': '#5b566e',
  'line-vwap': '#7a748f',
  'lvl-stop': '#c23a2b',
  'lvl-trail': '#8f5600',
  'lvl-target': '#0f7a52',
}

const DARK_SPEC = {
  bg: '#000000',
  surface: '#0b0a0f',
  'surface-2': '#111017',
  'row-hover': '#15131c',
  'row-sel': '#1b1729',
  border: '#1d1b25',
  'border-strong': '#2c2937',
  grid: '#17151e',
  text: '#ece9f5',
  'text-strong': '#ffffff',
  'text-dim': '#a6a0ba',
  'text-faint': '#8a849e',
  head: '#a6a0ba',
  accent: '#cbbffa',
  'accent-soft': '#1b1729',
  'accent-line': '#8f7ae6',
  focus: '#8f7ae6',
  primary: '#b9a8f5',
  'primary-text': '#0b0a0f',
  up: '#6bdba6',
  'up-soft': '#0e2119',
  down: '#e8735c',
  'down-soft': '#2a1511',
  warn: '#e5ab52',
  'warn-soft': '#221a0d',
  ok: '#6bdba6',
  bad: '#e8735c',
  'ma-fast': '#a6a0ba',
  'ma-slow': '#69637d',
  'mk-news': '#857f99',
  'mk-ai': '#f3f1fa',
  'mk-order': '#bdb7cf',
  'mk-setup': '#a6a0ba',
  'line-vwap': '#857f99',
  'lvl-stop': '#e8735c',
  'lvl-trail': '#e5ab52',
  'lvl-target': '#6bdba6',
}

const TEXT_CONTRAST_PAIRS = [
  ['text', 'surface'],
  ['text-dim', 'surface'],
  ['text-faint', 'surface'],
  ['text-faint', 'bg'],
  ['accent', 'surface'],
  ['accent', 'accent-soft'],
  ['up', 'up-soft'],
  ['down', 'down-soft'],
  ['warn', 'warn-soft'],
  ['primary-text', 'primary'],
  ['up', 'surface'],
  ['down', 'surface'],
  ['down', 'row-sel'],
]

const GRAPHIC_CONTRAST_PAIRS = [
  ['focus', 'surface'],
  ['ma-slow', 'surface'],
  ['mk-news', 'surface'],
]

function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, '')
}

function extractRuleBlock(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`, 'g')
  const matches = [...css.matchAll(re)]
  assert.equal(matches.length, 1, `Expected exactly one "${selector}" block, found ${matches.length}`)
  return matches[0][1]
}

function parseDeclarations(block) {
  const props = {}
  for (const part of block.split(';')) {
    const idx = part.indexOf(':')
    if (idx === -1) continue
    const key = part.slice(0, idx).trim()
    const val = part.slice(idx + 1).trim()
    if (key) props[key] = val
  }
  return props
}

function resolveColor(props, tokenName, seen = new Set()) {
  if (seen.has(tokenName)) throw new Error(`Cycle resolving --${tokenName}`)
  const raw = props[`--${tokenName}`]
  if (raw === undefined) return undefined
  const m = raw.match(/^var\(\s*--([a-z0-9-]+)\s*\)$/i)
  if (!m) return raw.toLowerCase()
  seen.add(tokenName)
  return resolveColor(props, m[1], seen)
}

function relativeLuminance(hex) {
  const m = hex.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i)
  assert.ok(m, `Expected 6-digit hex color, got: ${hex}`)
  const [r, g, b] = [1, 2, 3].map((i) => {
    const c = parseInt(m[i], 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrastRatio(hexA, hexB) {
  const l1 = relativeLuminance(hexA)
  const l2 = relativeLuminance(hexB)
  const hi = Math.max(l1, l2)
  const lo = Math.min(l1, l2)
  return (hi + 0.05) / (lo + 0.05)
}

test('index.css has no prefers-color-scheme, @font-face, or fonts.googleapis', () => {
  const css = readFileSync(CSS_PATH, 'utf8')
  assert.doesNotMatch(css, /prefers-color-scheme/i)
  assert.doesNotMatch(css, /@font-face/i)
  assert.doesNotMatch(css, /fonts\.googleapis/i)
})

test('both theme blocks define every spec token with exact hex values and color-scheme', () => {
  const css = stripComments(readFileSync(CSS_PATH, 'utf8'))
  const lightProps = parseDeclarations(extractRuleBlock(css, ':root'))
  const darkProps = parseDeclarations(extractRuleBlock(css, ':root[data-theme="dark"]'))

  assert.equal(lightProps['color-scheme'], 'light')
  assert.equal(darkProps['color-scheme'], 'dark')
  assert.equal(lightProps['--sans'], '"Segoe UI", "Microsoft JhengHei", system-ui, sans-serif')
  assert.equal(lightProps['--mono'], '"Cascadia Mono", Consolas, ui-monospace, monospace')

  for (const [token, expectedHex] of Object.entries(LIGHT_SPEC)) {
    assert.equal(
      resolveColor(lightProps, token),
      expectedHex,
      `Light token --${token} mismatch`,
    )
  }

  for (const [token, expectedHex] of Object.entries(DARK_SPEC)) {
    assert.equal(
      resolveColor(darkProps, token),
      expectedHex,
      `Dark token --${token} mismatch`,
    )
  }
})

test('WCAG contrast requirements hold in both themes', () => {
  const css = stripComments(readFileSync(CSS_PATH, 'utf8'))
  const themes = [
    ['light', parseDeclarations(extractRuleBlock(css, ':root'))],
    ['dark', parseDeclarations(extractRuleBlock(css, ':root[data-theme="dark"]'))],
  ]

  for (const [name, props] of themes) {
    for (const [fg, bg] of TEXT_CONTRAST_PAIRS) {
      const fgHex = resolveColor(props, fg)
      const bgHex = resolveColor(props, bg)
      const ratio = contrastRatio(fgHex, bgHex)
      assert.ok(
        ratio >= 4.5,
        `${name} ${fg} (${fgHex}) / ${bg} (${bgHex}) contrast ${ratio.toFixed(2)} < 4.5`,
      )
    }
    for (const [fg, bg] of GRAPHIC_CONTRAST_PAIRS) {
      const fgHex = resolveColor(props, fg)
      const bgHex = resolveColor(props, bg)
      const ratio = contrastRatio(fgHex, bgHex)
      assert.ok(
        ratio >= 3,
        `${name} ${fg} (${fgHex}) / ${bg} (${bgHex}) contrast ${ratio.toFixed(2)} < 3`,
      )
    }
  }
})
