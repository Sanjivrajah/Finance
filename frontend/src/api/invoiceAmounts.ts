export function rmToSen(value: string): number {
  const match = /^(\d*)(?:\.(\d{0,2}))?$/.exec(value.trim())
  if (!match) return 0
  const amount = Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0'))
  return Number.isSafeInteger(amount) ? amount : 0
}

export function invoiceTotals(
  items: readonly { qty: number; unit_price_sen: number }[],
  discount: number,
  sstRate: number,
) {
  const lineTotals = items.map(({ qty, unit_price_sen }) =>
    Number.isFinite(qty) && qty > 0 ? Math.round(qty * unit_price_sen) : 0,
  )
  const subtotal = lineTotals.reduce((total, amount) => total + amount, 0)
  const disc = Math.max(0, Math.min(Math.round(discount), subtotal))
  const pct = Math.max(0, Math.min(Math.round(sstRate) || 0, 100))
  const taxable = subtotal - disc
  const sstSen = Math.round(taxable * pct / 100)
  return { lineTotals, subtotal, disc, pct, sstSen, totalSen: taxable + sstSen }
}
