import { describe, expect, it } from 'vitest';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';

describe('role helpers', () => {
  it('treats both owner names as the owner', () => {
    expect(isOwnerRole('admin')).toBe(true);
    expect(isOwnerRole('owner')).toBe(true);
    expect(isOwnerRole('pharmacist')).toBe(false);
    expect(isOwnerRole(undefined)).toBe(false);
  });

  it('lets an owner-role account through a list that names admin, as the API does', () => {
    // ROLE_ALIASES maps owner -> admin on the server, so every 'admin' check already passes an 'owner' row
    expect(hasAnyRole('owner', ['admin', 'pharmacist', 'inventory_manager'])).toBe(true);
    expect(hasAnyRole('admin', ['admin', 'pharmacist'])).toBe(true);
  });

  it('does not expand a retired staff name, because the API does not either', () => {
    expect(hasAnyRole('shift_manager', ['admin', 'pharmacist', 'inventory_manager'])).toBe(false);
    expect(hasAnyRole('inventory_manager', ['admin', 'pharmacist'])).toBe(false);
    expect(hasAnyRole('cashier', ['admin', 'assistant'])).toBe(false);
  });

  it('keeps a staff member to the list it is actually in', () => {
    expect(hasAnyRole('pharmacist', ['admin', 'pharmacist'])).toBe(true);
    expect(hasAnyRole('assistant', ['admin', 'pharmacist'])).toBe(false);
    expect(hasAnyRole(null, ['admin'])).toBe(false);
  });
});
