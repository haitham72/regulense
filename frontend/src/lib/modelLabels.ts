/** Backend model id -> display label for the "openai" provider slot. Shared between
 * ChatInput's provider button (reflects whichever model most recently answered) and
 * AssistantMessage's per-message fallback note. */
export const OPENAI_PROVIDER_MODEL_LABELS: Record<string, string> = {
  "gpt-6.1-terra": "GPT-6.1 Terra",
  "gpt-4o-mini": "GPT-4o mini",
  "glm-5.3-flash-free": "GLM 5.3 Flash",
};

export const OPENAI_PRIMARY_MODEL = "gpt-6.1-terra";
