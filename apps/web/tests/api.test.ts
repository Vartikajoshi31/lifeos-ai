import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch } from "@/lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("apiFetch", () => {
  it("sends credentials so the httpOnly session cookie is included", async () => {
    const fetchMock = stubFetch(
      new Response(JSON.stringify({ status: "ok" }), { status: 200 }),
    );

    await apiFetch("/healthz");

    const [, init] = fetchMock.mock.calls[0];
    expect(init.credentials).toBe("include");
  });

  it("returns undefined for 204 responses instead of parsing a body", async () => {
    stubFetch(new Response(null, { status: 204 }));
    await expect(apiFetch("/api/v1/auth/logout")).resolves.toBeUndefined();
  });

  it("raises ApiError carrying the problem+json payload", async () => {
    stubFetch(
      new Response(
        JSON.stringify({
          type: "about:blank",
          title: "Invalid email or password",
          status: 401,
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      ),
    );

    const error = await apiFetch("/api/v1/auth/login").catch((caught) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect((error as ApiError).problem?.title).toBe("Invalid email or password");
  });

  it("raises ApiError even when the error body is not json", async () => {
    stubFetch(new Response("gateway timeout", { status: 504 }));
    const error = await apiFetch("/healthz").catch((caught) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).problem).toBeNull();
  });
});
