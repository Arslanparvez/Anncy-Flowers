import test from 'node:test';
import assert from 'node:assert/strict';
import { apiError } from '../src/app/core/api-error.ts';

test('business conflicts show the API explanation', () => {
  assert.equal(apiError({error:{detail:'Return quantity exceeds the unreturned invoice quantity'}}),
    'Return quantity exceeds the unreturned invoice quantity');
});

test('validation errors show readable fields instead of object strings', () => {
  assert.equal(apiError({error:{detail:[{loc:['body','reason'],msg:'String should have at least 10 characters'}]}}),
    'reason: String should have at least 10 characters');
});
