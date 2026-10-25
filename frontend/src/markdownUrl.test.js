import assert from 'node:assert/strict'
import test from 'node:test'
import { markdownUrlTransform } from './markdownUrl.js'

test('raster data images stay in markdown', () => {
  assert.equal(
    markdownUrlTransform('data:image/png;base64,AAAA'),
    'data:image/png;base64,AAAA',
  )
  assert.equal(
    markdownUrlTransform('data:image/jpeg;base64,AAAA'),
    'data:image/jpeg;base64,AAAA',
  )
})

test('an svg data image is not kept as a markdown url', () => {
  const payload =
    'data:image/svg+xml;base64,' +
    Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>').toString('base64')
  const out = markdownUrlTransform(payload)
  assert.notEqual(out, payload)
  assert.ok(!String(out || '').includes('svg+xml'))
})
