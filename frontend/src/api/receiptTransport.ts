export const receiptApiEnabled = import.meta.env.VITE_RECEIPT_API === 'true'

const receiptRoute = /^\/api\/(capture|approvals|audit|policy|workspace)(?:[/?]|$)/

export function usesReceiptApi(path: string) {
  return receiptApiEnabled && receiptRoute.test(path)
}
