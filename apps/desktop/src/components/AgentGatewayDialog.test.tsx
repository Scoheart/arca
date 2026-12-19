import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentGatewayDialog } from "./AgentGatewayDialog";
import { ToastProvider } from "./Toast";

const mocks = vi.hoisted(() => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/core", () => ({ invoke: mocks.invoke }));

const target = {
  id: "antigravity", name: "Mac · Antigravity", backend: "antigravity",
  enabled: true, status: "connected", available: true, active: 0, clients: 0,
};
const other = {
  ...target, id: "opencode", name: "Mac · OpenCode", backend: "opencode",
};
const first = [[true, false], [false, true]];
const second = [[false, true], [true, false]];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  vi.setSystemTime(new Date("2026-12-19T12:00:00Z"));
  mocks.invoke.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function mount() {
  render(<ToastProvider><AgentGatewayDialog onClose={vi.fn()} /></ToastProvider>);
}

describe("AgentGatewayDialog pairing", () => {
  it("distinguishes relay streams from registered devices", async () => {
    mocks.invoke.mockImplementation(async (_command: string, args: { op: string; host: string | null }) => {
      if (args.op === "status") return { transport: true, agents: [{ ...target, clients: 1 }] };
      if (args.op === "clients") return { count: 1 };
      throw new Error("unexpected operation");
    });
    mount();
    await screen.findByText(target.name);
    expect(screen.getByText("中继在线")).toBeVisible();
    expect(screen.queryByText("已配对 1 台")).not.toBeInTheDocument();
    const row = screen.getByText(target.name).closest(".agw-row") as HTMLElement;
    await act(async () => { fireEvent.click(within(row).getByRole("button", { name: "检查配对" })); });
    expect(within(row).getByRole("button", { name: "已配对 1 台" })).toBeVisible();
    expect(mocks.invoke.mock.calls.filter(([, args]) => args.op !== "status"))
      .toEqual([["agent_gateway", { op: "clients", host: target.id }]]);
  });

  it("checks pairing after 5 and 15 seconds and stops once registered", async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date("2026-12-19T12:00:00Z"));
    let checks = 0;
    mocks.invoke.mockImplementation(async (_command: string, args: { op: string }) => {
      if (args.op === "status") return { transport: true, agents: [target] };
      if (args.op === "pairView") return { qr: first, expiresAt: Date.now() / 1000 + 120 };
      if (args.op === "clients") return { count: ++checks === 1 ? 0 : 1 };
      throw new Error("unexpected operation");
    });
    await act(async () => { mount(); });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "配对" })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(checks).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(screen.getByRole("button", { name: "已配对 1 台" })).toBeVisible();
    await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
    expect(checks).toBe(2);
    expect(mocks.invoke.mock.calls.filter(([, args]) => args.op === "pairView")).toHaveLength(1);
  });

  it("does not check expired codes or expose client lookup errors", async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date("2026-12-19T12:00:00Z"));
    let expiry = 4;
    mocks.invoke.mockImplementation(async (_command: string, args: { op: string }) => {
      if (args.op === "status") return { transport: true, agents: [target] };
      if (args.op === "pairView") return { qr: first, expiresAt: Date.now() / 1000 + expiry };
      if (args.op === "clients") throw new Error("synthetic-private-client-error");
      throw new Error("unexpected operation");
    });
    await act(async () => { mount(); });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "配对" })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
    expect(mocks.invoke.mock.calls.filter(([, args]) => args.op === "clients")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "返回设备列表" }));
    expiry = 120;
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "配对" })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(screen.getByRole("button", { name: "查询失败，重试" })).toBeVisible();
    expect(screen.queryByText(/synthetic-private-client-error/)).not.toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    expect(mocks.invoke.mock.calls.filter(([, args]) => args.op === "clients")).toHaveLength(1);
    expect(mocks.invoke.mock.calls.filter(([, args]) => args.op === "pairView")).toHaveLength(2);
  });

  it("generates only on request and expires without renewing until requested", async () => {
    let pairs = 0;
    mocks.invoke.mockImplementation(async (_command: string, args: { op: string; host: string | null }) => {
      if (args.op === "status") return { transport: true, agents: [other, target] };
      if (args.op === "pairView") {
        pairs++;
        return { qr: pairs === 1 ? first : second, expiresAt: Date.now() / 1000 + 2 };
      }
      throw new Error("unexpected operation");
    });
    mount();
    expect(await screen.findByText(target.name)).toBeVisible();
    expect(mocks.invoke.mock.calls).toEqual([["agent_gateway", { op: "status", host: null }]]);
    const row = screen.getByText(target.name).closest(".agw-row") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "配对" }));
    const qr = await screen.findByRole("img", { name: "设备配对二维码" });
    expect(screen.getByText(target.name)).toBeVisible();
    expect(qr.querySelector("path")).toHaveAttribute("d", expect.stringContaining("M0 0"));
    expect(mocks.invoke).toHaveBeenLastCalledWith("agent_gateway", { op: "pairView", host: target.id });
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.queryByRole("img", { name: "设备配对二维码" })).not.toBeInTheDocument();
    expect(pairs).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "重新生成" }));
    const renewed = await screen.findByRole("img", { name: "设备配对二维码" });
    expect(renewed.querySelector("path")).toHaveAttribute("d", expect.stringContaining("M1 0"));
    expect(pairs).toBe(2);
    expect(mocks.invoke).toHaveBeenLastCalledWith("agent_gateway", { op: "pairView", host: target.id });
    fireEvent.click(screen.getByRole("button", { name: "返回设备列表" }));
    await screen.findByText(other.name);
    expect(screen.queryByRole("img", { name: "设备配对二维码" })).not.toBeInTheDocument();
  });

  it("does not display raw pairing errors", async () => {
    mocks.invoke.mockImplementation(async (_command: string, args: { op: string }) => {
      if (args.op === "status") return { transport: true, agents: [target] };
      throw new Error("synthetic-private-pairing-payload");
    });
    mount();
    await screen.findByText(target.name);
    fireEvent.click(screen.getByRole("button", { name: "配对" }));
    await waitFor(() => expect(screen.getByText(/远程控制操作失败/)).toBeVisible());
    expect(screen.queryByText(/synthetic-private-pairing-payload/)).not.toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "设备配对二维码" })).not.toBeInTheDocument();
  });
});
