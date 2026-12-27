// Mantém o valor digitado em reais; a vírgula é usada só para centavos.
function parts(input) {
  const cleaned = String(input).replace(/[^0-9,]/g, '')
  if (!/[0-9]/.test(cleaned)) return null
  const comma = cleaned.indexOf(',')
  const whole = (comma === -1 ? cleaned : cleaned.slice(0, comma)).replace(/^0+(?=\d)/, '') || '0'
  const cents = comma === -1 ? null : cleaned.slice(comma + 1).replace(/\D/g, '').slice(0, 2)
  return { whole, cents }
}

function groupThousands(digits) {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.')
}

export function formatMoneyDraft(input) {
  const value = parts(input)
  if (!value) return ''
  return `R$ ${groupThousands(value.whole)}${value.cents === null ? '' : `,${value.cents}`}`
}

export function formatMoneyComplete(input) {
  const value = parts(input)
  if (!value) return ''
  return `R$ ${groupThousands(value.whole)},${(value.cents || '').padEnd(2, '0')}`
}

export function moneyDraftToDecimal(input) {
  const value = parts(input)
  if (!value) return ''
  return `${value.whole}.${(value.cents || '').padEnd(2, '0')}`
}
