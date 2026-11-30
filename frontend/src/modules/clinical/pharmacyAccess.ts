import { useAuth } from "../../auth/useAuth";

/**
 * Who may manage pharmacy stores, stock and medicine ingredients: holders of
 * `pharmacy.dispense`, or an Org Admin — the same rule the server applies
 * (apps/pharmacy/views.py `_require_stock_manager`). Hiding the controls is a
 * convenience; the server refuses the action regardless.
 */
export function useCanManagePharmacy() {
  const { profile, claims } = useAuth();
  const roles = claims?.roles?.length ? claims.roles : claims?.role ? [claims.role] : [];
  return (profile?.permissions ?? []).includes("pharmacy.dispense") || roles.includes("Org Admin");
}
