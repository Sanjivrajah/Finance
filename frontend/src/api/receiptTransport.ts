export const receiptApiEnabled = import.meta.env.VITE_RECEIPT_API === 'true'

const receiptRoute = /^\/api\/(capture|approvals|audit|policy|workspace|follow-ups|mail)(?:[/?]|$)/

export function usesReceiptApi(path: string) {
  return receiptApiEnabled && receiptRoute.test(path)
}

export const invoiceApiEnabled = import.meta.env.VITE_INVOICE_API === 'true'
