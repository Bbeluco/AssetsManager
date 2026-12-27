import assert from 'node:assert/strict'
import test from 'node:test'
import { formatMoneyComplete, formatMoneyDraft, moneyDraftToDecimal } from '../src/money.js'

test('digitar 12000 representa doze mil reais', () => {
  assert.equal(formatMoneyDraft('12000'), 'R$ 12.000')
  assert.equal(formatMoneyComplete('R$ 12.000'), 'R$ 12.000,00')
  assert.equal(moneyDraftToDecimal('R$ 12.000,00'), '12000.00')
})

test('aceita centavos com vírgula sem alterar o aporte', () => {
  assert.equal(formatMoneyDraft('12000,50'), 'R$ 12.000,50')
  assert.equal(moneyDraftToDecimal('R$ 12.000,50'), '12000.50')
})
