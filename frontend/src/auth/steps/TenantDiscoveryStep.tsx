import { useEffect, useState } from "react";
import { tenantDiscovery, type TenantBranding } from "../../lib/authApi";
import { ApiError } from "../../lib/apiClient";
import { cachedPlatformLogo, loadPlatformBranding } from "../../lib/brandingApi";
import { AuthButton, AuthField, SecureFooter } from "./AuthCard";
import { AlertTriangleIcon, ArrowRightIcon, MailIcon } from "./icons";

/**
 * Pre-login tenant discovery (docs/14-TENANT-BRANDED-LOGIN-UX.md) — a staff
 * member types their work email, the backend resolves their organization by
 * email domain, and the next step (TenantLoginStep) renders branded to that
 * tenant. An email with no account is refused by the server
 * (EMAIL_NOT_REGISTERED, owner's decision 2026-12-01) and stays on this form,
 * shown as the "couldn't continue" state from the mockups
 * (citramac-tenant-discovery-error.html); it never reaches the password step.
 * Platform staff (organization=None) are not a failure: `onSuccess` fires with
 * `tenant: null`, and TenantLoginStep.tsx renders generic platform branding.
 */
export function TenantDiscoveryStep({
  onSuccess,
  initialEmail = "",
  toast,
  toastVariant = "success",
}: {
  onSuccess: (email: string, tenant: TenantBranding | null) => void;
  initialEmail?: string;
  toast?: string | null;
  /** "warning" for a message explaining why the user landed back here (e.g.
   * a mid-session deactivation) rather than confirming something that just
   * succeeded — same banner slot, different tone. */
  toastVariant?: "success" | "warning";
}) {
  const [email, setEmail] = useState(initialEmail);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [platformLogo, setPlatformLogo] = useState<string | null>(cachedPlatformLogo);

  useEffect(() => {
    let cancelled = false;
    loadPlatformBranding()
      .then(({ logo }) => {
        if (!cancelled) setPlatformLogo(logo);
      })
      .catch((error: unknown) => {
        // The logo is optional; email discovery must remain available if branding can't load.
        // Say why it is missing, though — a blocked request (e.g. an origin the API doesn't allow)
        // otherwise leaves no trace.
        console.warn("Platform logo could not be loaded:", error);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setFieldError(null);
    setNotFound(false);
    if (!email.trim() || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setFieldError("Please enter a valid email address.");
      return;
    }
    setIsSubmitting(true);
    try {
      const { tenant } = await tenantDiscovery(email.trim());
      onSuccess(email.trim(), tenant);
    } catch (err) {
      if (err instanceof ApiError && err.code === "EMAIL_NOT_REGISTERED") {
        setNotFound(true);
      } else {
        setFieldError(err instanceof ApiError ? err.message : "Something went wrong.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center auth-background px-4 py-8">
      <div className="w-full max-w-md overflow-hidden rounded-lg border border-surface-border bg-surface-card px-11 pb-7 pt-11 shadow-md">
        {platformLogo && (
          <img
            src={platformLogo}
            alt="CITRAMAC logo"
            className="mx-auto h-32 w-[320px] max-w-full object-contain"
          />
        )}
        <h1 className="text-center font-display text-[25px] font-semibold leading-tight text-ink-900">
          Welcome to CITRAMAC
        </h1>
        <p className="mx-auto mt-3 max-w-[310px] text-center text-sm leading-relaxed text-ink-500">
          To continue, please enter your organization email address.
        </p>

        {toast && !notFound && (
          <p
            role="status"
            className={
              toastVariant === "warning"
                ? "mt-4 rounded-sm bg-status-amber-tint px-3 py-2 text-center text-sm text-status-amber"
                : "mt-4 rounded-sm bg-brand-green-tint px-3 py-2 text-center text-sm text-brand-green-dark"
            }
          >
            {toast}
          </p>
        )}

        <form onSubmit={handleSubmit} className="mt-6 flex flex-col gap-1">
          <AuthField
            label="Email Address"
            type="email"
            name="email"
            autoComplete="email"
            required
            icon={<MailIcon className="h-[17px] w-[17px]" />}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="name@yourorganisation.co.ke"
            aria-invalid={fieldError || notFound ? "true" : undefined}
          />
          <p role="alert" className="min-h-[18px] text-[11px] text-status-red">
            {fieldError}
          </p>

          {notFound && (
            <div className="mb-2 flex items-start gap-2.5 rounded-md bg-status-red-tint px-3.5 py-3 text-xs leading-relaxed text-status-red-strong">
              <AlertTriangleIcon className="mt-0.5 h-[17px] w-[17px] flex-shrink-0" />
              <span>
                <strong className="mb-0.5 block font-semibold text-status-red-strong">
                  We couldn&rsquo;t continue with the information provided.
                </strong>
                Please check the email address and try again.
              </span>
            </div>
          )}

          <AuthButton disabled={isSubmitting} className="mt-1 gap-3">
            {isSubmitting ? "Checking email..." : notFound ? "Try Again" : "Continue"}
            {!isSubmitting && <ArrowRightIcon className="h-[18px] w-[18px]" />}
          </AuthButton>
        </form>

        <div className="mt-7" />
        <SecureFooter label="Your data is secure and encrypted" edgeClassName="-mx-11 -mb-7" />
      </div>
    </div>
  );
}
