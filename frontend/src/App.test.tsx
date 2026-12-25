import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const open = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>
  );

test("a first visit lands in the chat, ready to type, with example questions", () => {
  open();
  expect(screen.getByPlaceholderText("Ask about regulations...")).toBe(document.activeElement);
  expect(screen.getByText(/Every answer cites the document, version and page/)).toBeTruthy();
  expect(screen.getByRole("button", { name: /license application is rejected|What happens if/ })).toBeTruthy();
  expect(screen.getByRole("button", { name: "GPT-6.1 Terra" })).toBeTruthy();
});

test("nothing opens by itself; the Tips button opens and closes the pop-up", () => {
  open();
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Feature tips" }));
  expect(screen.getByRole("dialog", { name: "ReguLense feature tips" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
