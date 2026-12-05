import { connectLiveVoice, type VoiceSession } from '../api/client.ts'

/** Browser WebRTC for the Voice CFO. Audio flows browser ⇄ OpenAI directly; the function calls on the data channel
 *  are executed by *our* backend. Two ways to exchange the SDP offer for an answer:
 *  - Realtime: post it straight to OpenAI with the backend-minted client secret (`ek_…`).
 *  - GPT-Live: post it to our backend, which creates the Live session with the API key (no browser credential). */

export class MicrophoneError extends Error {}

export interface RealtimeCall {
  pc: RTCPeerConnection
  dc: RTCDataChannel
  mic: MediaStream
  remote: MediaStream | null
  send: (event: Record<string, unknown>) => void
  setMuted: (muted: boolean) => void
  close: () => void
}

export interface RealtimeHandlers {
  onEvent: (event: Record<string, unknown>) => void
  onRemoteStream: (stream: MediaStream) => void
  onClosed: () => void
}

type Sdp = { type: RTCSdpType; sdp: string }
/** Offer SDP in, answer SDP out. */
type SdpExchange = (offer: string) => Promise<string>

function gatherComplete(pc: RTCPeerConnection): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      if (pc.iceGatheringState === 'complete') {
        pc.removeEventListener('icegatheringstatechange', done)
        resolve()
      }
    }
    pc.addEventListener('icegatheringstatechange', done)
    window.setTimeout(resolve, 2500) // host + srflx candidates are enough; don't wait for slow relays
  })
}

async function connectWebRTC(audio: HTMLAudioElement, handlers: RealtimeHandlers, exchange: SdpExchange): Promise<RealtimeCall> {
  let mic: MediaStream
  try {
    mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
  } catch (err) {
    const name = err instanceof DOMException ? err.name : ''
    throw new MicrophoneError(
      name === 'NotAllowedError'
        ? 'Microphone access was blocked. Allow it in your browser, or type instead.'
        : 'No microphone was found. You can type instead.',
    )
  }

  const pc = new RTCPeerConnection()
  let remote: MediaStream | null = null
  pc.ontrack = (e) => {
    remote = e.streams[0] ?? new MediaStream([e.track])
    audio.srcObject = remote
    void audio.play().catch(() => undefined)
    handlers.onRemoteStream(remote)
  }
  for (const track of mic.getAudioTracks()) pc.addTrack(track, mic)
  // create the event channel (and its listeners) before the offer so it is part of the negotiation
  const dc = pc.createDataChannel('oai-events')
  dc.onmessage = (e) => {
    try {
      handlers.onEvent(JSON.parse(String(e.data)) as Record<string, unknown>)
    } catch {
      // ignore non-JSON frames
    }
  }
  dc.onclose = () => handlers.onClosed()

  const close = () => {
    dc.onclose = null
    mic.getTracks().forEach((t) => t.stop())
    try {
      dc.close()
    } catch {
      // already closed
    }
    pc.close()
    audio.srcObject = null
  }

  try {
    await pc.setLocalDescription(await pc.createOffer())
    await gatherComplete(pc)
    const offer = pc.localDescription?.sdp
    if (!offer) throw new Error('The browser could not prepare the call.')
    const answer: Sdp = { type: 'answer', sdp: await exchange(offer) }
    await pc.setRemoteDescription(answer)
  } catch (err) {
    close()
    throw err
  }

  return {
    pc,
    dc,
    mic,
    get remote() {
      return remote
    },
    send: (event) => {
      if (dc.readyState === 'open') dc.send(JSON.stringify(event))
    },
    setMuted: (muted) => mic.getAudioTracks().forEach((t) => (t.enabled = !muted)),
    close,
  }
}

/** Realtime: the browser posts its offer to OpenAI with the short-lived client secret. */
export async function connectRealtime(session: VoiceSession, audio: HTMLAudioElement, handlers: RealtimeHandlers): Promise<RealtimeCall> {
  const secret = session.client_secret?.value
  const url = session.connect_url
  if (!secret || !url) throw new Error('The server did not return a voice credential.')
  return connectWebRTC(audio, handlers, async (offer) => {
    const res = await fetch(url, {
      method: 'POST',
      body: offer,
      headers: { Authorization: `Bearer ${secret}`, 'Content-Type': 'application/sdp' },
    })
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`
      try {
        const body = (await res.json()) as { error?: { message?: string } }
        if (body.error?.message) detail = body.error.message
      } catch {
        // not JSON
      }
      throw new Error(`OpenAI refused the voice connection: ${detail}`)
    }
    return res.text()
  })
}

/** GPT-Live: the browser posts its offer to our backend, which creates the Live session server-side. */
export async function connectLive(session: VoiceSession, audio: HTMLAudioElement, handlers: RealtimeHandlers): Promise<RealtimeCall> {
  if (!session.connect_url) throw new Error('The server did not say where to connect the call.')
  return connectWebRTC(audio, handlers, async (offer) => (await connectLiveVoice(session.session_id, offer)).sdp)
}

export function opened(call: RealtimeCall, timeoutMs = 10_000): Promise<void> {
  if (call.dc.readyState === 'open') return Promise.resolve()
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error('The voice channel did not open. Check your connection and try again.')), timeoutMs)
    call.dc.addEventListener(
      'open',
      () => {
        window.clearTimeout(timer)
        resolve()
      },
      { once: true },
    )
  })
}

export interface Usage {
  input_text: number
  cached_text: number
  input_audio: number
  cached_audio: number
  output_text: number
  output_audio: number
}

export const emptyUsage = (): Usage => ({ input_text: 0, cached_text: 0, input_audio: 0, cached_audio: 0, output_text: 0, output_audio: 0 })

const n = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

/** Add one `response.done` usage block (Realtime GA shape) to the running session total. */
export function addUsage(total: Usage, usage: unknown): Usage {
  const u = (usage ?? {}) as Record<string, unknown>
  const input = (u.input_token_details ?? {}) as Record<string, unknown>
  const cached = (input.cached_tokens_details ?? {}) as Record<string, unknown>
  const output = (u.output_token_details ?? {}) as Record<string, unknown>
  return {
    input_text: total.input_text + n(input.text_tokens),
    cached_text: total.cached_text + n(cached.text_tokens),
    input_audio: total.input_audio + n(input.audio_tokens),
    cached_audio: total.cached_audio + n(cached.audio_tokens),
    output_text: total.output_text + n(output.text_tokens),
    output_audio: total.output_audio + n(output.audio_tokens),
  }
}

/** GPT-Live: voice seconds (the latest cumulative `session.usage.updated`) + the backend model's tokens. */
export interface LiveUsage {
  live_seconds: number
  backend_input: number
  backend_cached: number
  backend_output: number
}

export const emptyLiveUsage = (): LiveUsage => ({ live_seconds: 0, backend_input: 0, backend_cached: 0, backend_output: 0 })

/** Add one backend `response.completed` usage block (Responses shape; reasoning tokens are part of output). */
export function addBackendUsage(total: LiveUsage, usage: unknown): LiveUsage {
  const u = (usage ?? {}) as Record<string, unknown>
  const input = (u.input_tokens_details ?? {}) as Record<string, unknown>
  return {
    ...total,
    backend_input: total.backend_input + n(u.input_tokens),
    backend_cached: total.backend_cached + n(input.cached_tokens),
    backend_output: total.backend_output + n(u.output_tokens),
  }
}
