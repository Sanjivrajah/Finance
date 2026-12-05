import { useEffect, useEffectEvent } from 'react'

export function useInvoiceEvents(onChange: () => void) {
  const changed = useEffectEvent(onChange)

  useEffect(() => {
    const stream = new EventSource('/api/invoices/events')
    stream.addEventListener('invoice.changed', () => changed())
    return () => stream.close()
  }, [])
}
