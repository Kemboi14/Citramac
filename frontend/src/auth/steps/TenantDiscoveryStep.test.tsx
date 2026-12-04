import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { TenantDiscoveryStep } from "./TenantDiscoveryStep";
import { resetPlatformBrandingCache } from "../../lib/brandingApi";

function renderStep() {
  const onSuccess = vi.fn();
  render(
    <MemoryRouter>
      <TenantDiscoveryStep onSuccess={onSuccess} />
    </MemoryRouter>,
  );
  return onSuccess;
}

describe("TenantDiscoveryStep", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    resetPlatformBrandingCache();
  });

  it("shows the not-found state and never calls onSuccess for a genuinely unknown email", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        text: async () =>
          JSON.stringify({ error: { code: "EMAIL_NOT_REGISTERED", message: "Not registered" } }),
      }),
    );
    const onSuccess = renderStep();

    fireEvent.change(screen.getByLabelText("Email Address"), {
      target: { value: "someone@unknown-domain.test" },
    });
    fireEvent.click(screen.getByRole("button", { name: /continue/i }));

    await waitFor(() =>
      expect(
        screen.getByText(/We couldn.t continue with the information provided\./),
      ).toBeInTheDocument(),
    );
    // The title stays the welcome; the refusal is shown only in the alert.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Welcome to CITRAMAC");
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it("calls onSuccess with a null tenant for a platform-staff email, not the not-found state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ tenant: null }),
      }),
    );
    const onSuccess = renderStep();

    fireEvent.change(screen.getByLabelText("Email Address"), {
      target: { value: "root@platform.test" },
    });
    fireEvent.click(screen.getByRole("button", { name: /continue/i }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith("root@platform.test", null));
    expect(
      screen.queryByText("We couldn't continue with the information provided."),
    ).not.toBeInTheDocument();
  });

  it("shows the platform logo configured by Super Admin", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => ({
        ok: true,
        status: 200,
        text: async () =>
          JSON.stringify(
            url.includes("/platform/branding/")
              ? { logo: "https://example.test/platform-logo.png" }
              : { tenant: null },
          ),
      })),
    );
    renderStep();

    expect(await screen.findByRole("img", { name: "CITRAMAC logo" })).toHaveAttribute(
      "src",
      "https://example.test/platform-logo.png",
    );
  });
});
