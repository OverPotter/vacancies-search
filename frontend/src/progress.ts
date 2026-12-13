import type { SearchProgress } from './search'

export const progressStream = 'application/x-ndjson'
type ProgressFrame<T> = ({ type: 'progress' } & SearchProgress)
  | { type: 'result'; payload: T }
  | { type: 'error'; error: string }

export async function readProgress<T>(response: Response, onProgress: (progress: SearchProgress) => void,
  interrupted: string): Promise<T> {
  if (!response.body || !response.headers.get('content-type')?.startsWith(progressStream)) {
    return response.json()
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let remainder = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      const lines = (remainder + value).split('\n')
      remainder = lines.pop() ?? ''
      for (const line of lines) {
        const frame: ProgressFrame<T> = JSON.parse(line)
        if (frame.type === 'result') return frame.payload
        if (frame.type === 'error') throw new Error(frame.error)
        onProgress(frame)
      }
    }
  } finally {
    reader.releaseLock()
  }
  throw new Error(interrupted)
}
