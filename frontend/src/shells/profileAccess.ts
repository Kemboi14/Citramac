import type { MyProfile } from "../lib/myProfileApi";

/** Org Admin's built-in role name is locked (guide.md 2026-11-03), so it can be
 * recognised by name here. The server checks the role's system key. */
export function isOrgAdminProfile(profile: MyProfile | null | undefined) {
  return Boolean(profile?.role_names?.includes("Org Admin"));
}
