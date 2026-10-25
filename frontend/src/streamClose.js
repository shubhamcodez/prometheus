/** A chat stream that ends without a done event is not a finished reply. */
export function closedStreamError(signal) {
  if (signal?.aborted) {
    const abortErr = new DOMException('Aborted', 'AbortError')
    return abortErr
  }
  const err = new Error('The reply stopped before it finished.')
  err.code = 'STREAM_CLOSED'
  return err
}
