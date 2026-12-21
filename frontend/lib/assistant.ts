/** Which responder wrote an Ask AI answer (AskResponse.responder), in words. */
export function responderLabel(responder: string): string {
  return responder.startsWith("ollama:")
    ? `answered by the local model (${responder.slice("ollama:".length)})`
    : "answered from the measured numbers (no language model running)";
}
