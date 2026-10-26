import { readFileSync, writeFileSync } from 'node:fs'

const svg = readFileSync(new URL('../public/prometheus.svg', import.meta.url), 'utf8')
const paths = [...svg.matchAll(/<path fill="[^"]+" d="([^"]+)"/g)].map((match) => match[1])
if (paths.length !== 3) throw new Error(`expected 3 paths, got ${paths.length}`)
const names = ['LOGO_FLAME', 'LOGO_CORE', 'LOGO_EMBER']
const body = names.map((name, index) => `export const ${name} = ${JSON.stringify(paths[index])}`).join('\n') + '\n'
writeFileSync(new URL('./logoPaths.js', import.meta.url), body)
