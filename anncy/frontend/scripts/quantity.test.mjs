import test from 'node:test';
import assert from 'node:assert/strict';
import { isWholeSaleQuantity, formatQuantity, fils } from '../src/app/core/money.ts';

test('POS accepts positive whole unit quantities within the supported limit', () => {
  for (const value of [1, 2, 10, 12, 1000]) assert.equal(isWholeSaleQuantity(value), true);
});

test('empty editing values and fractional, invalid or oversized quantities cannot be submitted', () => {
  for (const value of [null, undefined, '', '2', 0, -1, 0.5, 1.5, 1001, NaN, Infinity]) {
    assert.equal(isWholeSaleQuantity(value), false);
  }
});

test('invoices show whole quantities without trailing decimal zeroes', () => {
  assert.equal(formatQuantity(1000), '1');
  assert.equal(formatQuantity(2000), '2');
  assert.equal(formatQuantity(12000), '12');
  assert.equal(formatQuantity(1000000), '1000');
  assert.equal(formatQuantity(0), '0');
});

test('historical fractional quantities and stock movements retain their precise values', () => {
  assert.equal(formatQuantity(1500), '1.5');
  assert.equal(formatQuantity(1250), '1.25');
  assert.equal(formatQuantity(1201), '1.201');
  assert.equal(formatQuantity(-1000), '-1');
});

test('KWD amounts still retain all three decimal places', () => {
  assert.equal(fils(5500), '5.500');
  assert.equal(fils(1), '0.001');
});
