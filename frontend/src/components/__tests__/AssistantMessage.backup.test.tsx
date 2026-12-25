import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import AssistantMessage from "../AssistantMessage";
import type { Message } from "../../types/api";

afterEach(cleanup);

function show(extra: Record<string, unknown>) {
  const message = {
    id: "1", role: "assistant", content: "Answer.", timestamp: 0,
    response: { abstained: false, answer: "Answer.", retrieved_chunks: [], ...extra },
  } as unknown as Message;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AssistantMessage message={message} streamingText="" steps={[]} isStreaming={false} question="q"
        onAskFollowUp={() => {}} askPending={false} provider="openai" model={undefined} />
    </QueryClientProvider>
  );
}

test("a rate-limited answer says so and names the lighter model", () => {
  show({ model_used: "gpt-4o-mini", rate_limited: true });
  expect(screen.getByText(/Answered by/).textContent).toMatch(/GPT-4o mini.*several questions/);
});

test("a backup answer names the backup model", () => {
  show({ model_used: "glm-5.3-flash-free", fallback_used: true });
  expect(screen.getByText(/Answered by/).textContent).toMatch(/GLM 5.3 Flash.*temporarily unavailable/);
});
