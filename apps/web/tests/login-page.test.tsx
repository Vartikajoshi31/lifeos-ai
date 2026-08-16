import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
}));

import LoginPage from "@/app/login/page";
import { ApiError, api } from "@/lib/api";

describe("LoginPage", () => {
  beforeEach(() => {
    push.mockReset();
    vi.restoreAllMocks();
  });

  it("signs in and navigates to the dashboard", async () => {
    const login = vi
      .spyOn(api, "login")
      .mockResolvedValue({ access_token: "token", expires_at: "" });

    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText(/email/i), "user@example.com");
    await userEvent.type(screen.getByLabelText(/password/i), "a-long-password");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(login).toHaveBeenCalledWith("user@example.com", "a-long-password");
  });

  it("shows the server problem title when credentials are rejected", async () => {
    vi.spyOn(api, "login").mockRejectedValue(
      new ApiError(401, {
        type: "about:blank",
        title: "Invalid email or password",
        status: 401,
      }),
    );

    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText(/email/i), "user@example.com");
    await userEvent.type(screen.getByLabelText(/password/i), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Invalid email or password",
    );
    expect(push).not.toHaveBeenCalled();
  });
});
