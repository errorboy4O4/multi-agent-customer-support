// The wake screen's diagnosis (22 Dec 2026 review; D27). Run with `npm test`.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { waitingStatus } from './wakeStatus.ts'

test('one failed check says only that it is connecting', () => {
  assert.equal(waitingStatus([], true), 'connecting')
  assert.equal(waitingStatus(['network'], true), 'connecting')
  assert.equal(waitingStatus(['timeout'], false), 'connecting')
})

test('checks that fail at once, or a browser that reports no network, mean the visitor is offline', () => {
  assert.equal(waitingStatus(['network', 'network'], true), 'offline')
  assert.equal(waitingStatus(['timeout', 'timeout'], false), 'offline')
})

test('a held request or a server error means the server is reachable and still starting', () => {
  assert.equal(waitingStatus(['timeout', 'timeout'], true), 'starting')
  assert.equal(waitingStatus(['network', 'http'], true), 'starting')
  assert.equal(waitingStatus(['http', 'network', 'timeout'], true), 'starting')
})

test('only the latest two checks count, so a connection that comes back changes the answer', () => {
  assert.equal(waitingStatus(['network', 'network', 'timeout', 'timeout'], true), 'starting')
  assert.equal(waitingStatus(['timeout', 'network', 'network'], true), 'offline')
})
