// The account that owns the pharmacy. Mirrors OWNER_ROLES in backend/app/core/permissions.py:
// 'admin' is the role the setup wizard creates, 'owner' is the older alias the API still accepts
// as an owner (and still lets an owner create). Comparing against a single literal here would
// silently treat an 'owner' account as staff.
export const OWNER_ROLES: readonly string[] = ['admin', 'owner'];

export const isOwnerRole = (role?: string | null): boolean => !!role && OWNER_ROLES.includes(role);
