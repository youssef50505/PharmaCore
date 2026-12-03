// The account that owns the pharmacy. Mirrors OWNER_ROLES in backend/app/core/permissions.py:
// 'admin' is the role the setup wizard creates, 'owner' is the older alias the API still accepts
// as an owner (and still lets an owner create). Comparing against a single literal here would
// silently treat an 'owner' account as staff.
export const OWNER_ROLES: readonly string[] = ['admin', 'owner'];

export const isOwnerRole = (role?: string | null): boolean => !!role && OWNER_ROLES.includes(role);

// The API lets an owner-role account through every check that names 'admin' (ROLE_ALIASES: owner -> admin),
// so a screen whose button list names 'admin' must let it through too. A retired staff name is NOT expanded:
// the alias runs one way (a 'shift_manager' row is not a pharmacist), and the API refuses those rows as well.
export const hasAnyRole = (role: string | null | undefined, allowed: readonly string[]): boolean =>
  isOwnerRole(role) || (!!role && allowed.includes(role));
